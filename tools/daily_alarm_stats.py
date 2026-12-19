#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
每日报警统计 — 按天循环统计三大类报警并写入 MySQL 数据库
===========================================================
功能：
  1. 扫描 data/Log/Log/ 目录，提取所有唯一日期
  2. 对每个日期，运行 extract_alarm_events.py 提取报警事件
  3. 解析报告，获取三大类报警指标：
     - 异常事件总数 (total_events)
     - ERROR 级别事件数 (error_events)
     - 独立报警信号数 (alarm_signals)
  4. 计算比例（ERROR占比、独立报警占比）
  5. 创建 daily_alarm_stats 表（如果不存在）并插入所有日期的统计数据

用法：
    # 统计所有日期（全量）
    python daily_alarm_stats.py

    # 仅统计指定日期范围
    python daily_alarm_stats.py --start 2026-02-19 --end 2026-03-15

    # 仅统计指定日期
    python daily_alarm_stats.py --dates 2026-02-19,2026-02-20,2026-02-21

    # 静默模式（减少控制台输出）
    python daily_alarm_stats.py --quiet

    # 不跳过已有数据（默认跳过已存在的日期）
    python daily_alarm_stats.py --force

依赖：
    - Python 3.12, pymysql
    - alarm_tools.py（同目录）
    - extract_alarm_events.py（skills/root-cause-analysis/scripts/）
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path
from typing import Optional

import pymysql

# ---- 路径配置 ----
PROJECT_ROOT = Path(__file__).resolve().parent.parent  # deepagent_plc/
LOG_DIR = PROJECT_ROOT / "data" / "Log" / "Log"
EXTRACT_SCRIPT = PROJECT_ROOT / "skills" / "root-cause-analysis" / "scripts" / "extract_alarm_events.py"
TMP_REPORT_DIR = PROJECT_ROOT / "data" / "tmp_alarm_reports"

# ---- 数据库配置（统一由 core.config_manager 管理） ----
from core.config_manager import get_db_config, get_connection as _get_connection

# DDL 真相源已迁移至 skills/mysql-skill/schema/misc.json
# （改表结构 → 改本文件后运行 extract_mysql_ddl.py 重新提取）
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from db_schema import get_table_ddl  # noqa: E402

TABLE_NAME = "daily_alarm_stats"

# ---- 日志 ----
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-5s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("daily_alarm_stats")


# ============================================================
# 1. 扫描日志目录获取所有唯一日期
# ============================================================
def get_unique_dates(
    start: Optional[str] = None,
    end: Optional[str] = None,
    dates: Optional[list[str]] = None,
) -> list[str]:
    """
    从日志目录扫描所有唯一日期，可选按范围过滤。

    Returns:
        排序后的日期列表，格式 YYYY-MM-DD
    """
    if not LOG_DIR.exists():
        logger.error("日志目录不存在: %s", LOG_DIR)
        return []

    all_dates: set[str] = set()
    for f in LOG_DIR.iterdir():
        m = re.search(r"log_(\d{4}-\d{2}-\d{2})", f.name)
        if m:
            all_dates.add(m.group(1))

    if not all_dates:
        logger.warning("日志目录中未找到任何日志文件")
        return []

    sorted_dates = sorted(all_dates)

    # 如果指定了 --dates，直接使用
    if dates:
        valid = [d for d in dates if d in all_dates]
        missing = set(dates) - set(valid)
        if missing:
            logger.warning("以下日期没有日志文件，将跳过: %s", sorted(missing))
        return sorted(valid)

    # 按范围过滤
    if start and end:
        sorted_dates = [d for d in sorted_dates if start <= d <= end]
    elif start:
        sorted_dates = [d for d in sorted_dates if d >= start]
    elif end:
        sorted_dates = [d for d in sorted_dates if d <= end]

    return sorted_dates


# ============================================================
# 2. 运行 extract_alarm_events.py 并解析报告
# ============================================================
def run_extract_for_date(date_str: str, output_path: Path) -> bool:
    """
    对指定日期运行 extract_alarm_events.py。

    Returns:
        True 成功, False 失败
    """
    cmd = [
        sys.executable,
        str(EXTRACT_SCRIPT),
        "--date", date_str,
        "--output", str(output_path),
    ]
    logger.info("[%s] 开始提取报警事件...", date_str)
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            cwd=str(PROJECT_ROOT),
        )
        if result.returncode != 0:
            logger.error("[%s] 脚本执行失败 | rc=%d | stderr=%s",
                         date_str, result.returncode, result.stderr.strip()[:200])
            return False

        if not output_path.exists():
            logger.error("[%s] 报告文件未生成: %s", date_str, output_path)
            return False

        logger.info("[%s] 报告生成成功: %s", date_str, output_path)
        return True
    except subprocess.TimeoutExpired:
        logger.error("[%s] 脚本执行超时（300秒）", date_str)
        return False
    except Exception as e:
        logger.exception("[%s] 脚本执行异常: %s", date_str, e)
        return False


def parse_report_metrics(report_path: Path) -> Optional[dict]:
    """
    从 Markdown 报告中提取三大类报警指标。

    复用了 alarm_tools.parse_report() 的核心正则逻辑。

    Returns:
        {"total_events": int, "error_events": int, "alarm_signals": int}
        解析失败返回 None
    """
    if not report_path.exists():
        return None

    content = report_path.read_text(encoding="utf-8")

    metrics: dict = {
        "total_events": 0,
        "error_events": 0,
        "alarm_signals": 0,
    }

    # 从报告中提取数字（支持中文和英文两种格式）
    # 格式1: "- ERROR 级别事件: 334 条" 或 "- ERROR 级别事件数: 334"
    error_m = re.search(r"ERROR\s*级别事件[数]?\s*[：:]\s*(\d+)", content)
    if error_m:
        metrics["error_events"] = int(error_m.group(1))

    # 格式2: "- 独立报警信号: 152 条" 或 "- 独立报警信号数: 152"
    alarm_m = re.search(r"独立报警信号[数]?\s*[：:]\s*(\d+)", content)
    if alarm_m:
        metrics["alarm_signals"] = int(alarm_m.group(1))

    # 格式3: "- 合计: 486 条" 或 "- 总异常事件数: 486"
    total_m = re.search(r"(?:合计|异常事件总[数]?|总异常事件[数]?)\s*[：:]\s*(\d+)", content)
    if total_m:
        metrics["total_events"] = int(total_m.group(1))
    else:
        # 如果没找到"合计"，则 total = error + alarm
        metrics["total_events"] = metrics["error_events"] + metrics["alarm_signals"]

    # 验证：如果全为零且报告中也明确写了"0 条"/"0 条"，这也是合法数据
    # 仅在正则完全没匹配到任何数字时才认为解析失败
    has_any_match = error_m or alarm_m or total_m
    if not has_any_match:
        logger.warning("报告解析失败，未找到任何报警指标数字: %s", report_path)
        return None

    return metrics


# ============================================================
# 3. 数据库操作
# ============================================================
def ensure_table(conn) -> None:
    """创建 daily_alarm_stats 表（如果不存在）"""
    ddl = get_table_ddl("daily_alarm_stats")
    with conn.cursor() as cur:
        cur.execute(ddl)
    conn.commit()
    logger.info("表 %s 已就绪", TABLE_NAME)


def date_already_exists(conn, date_str: str) -> bool:
    """检查某日期的统计数据是否已存在"""
    sql = f"SELECT COUNT(*) FROM `{TABLE_NAME}` WHERE `report_date` = %s"
    with conn.cursor() as cur:
        cur.execute(sql, (date_str,))
        return cur.fetchone()[0] > 0


def insert_daily_stats(conn, date_str: str, metrics: dict) -> bool:
    """
    插入或更新一条每日报警统计记录。

    Returns:
        True 成功, False 失败
    """
    total = metrics["total_events"]
    error = metrics["error_events"]
    alarm = metrics["alarm_signals"]

    # 计算比例（分母为0时比例记0）
    error_pct = round(error / total * 100, 2) if total > 0 else 0.00
    alarm_pct = round(alarm / total * 100, 2) if total > 0 else 0.00

    sql = f"""
    INSERT INTO `{TABLE_NAME}`
        (`report_date`, `total_events`, `error_events`, `alarm_signals`, `error_pct`, `alarm_pct`)
    VALUES
        (%s, %s, %s, %s, %s, %s)
    ON DUPLICATE KEY UPDATE
        `total_events`  = VALUES(`total_events`),
        `error_events`  = VALUES(`error_events`),
        `alarm_signals` = VALUES(`alarm_signals`),
        `error_pct`     = VALUES(`error_pct`),
        `alarm_pct`     = VALUES(`alarm_pct`)
    """
    try:
        with conn.cursor() as cur:
            cur.execute(sql, (date_str, total, error, alarm, error_pct, alarm_pct))
        conn.commit()
        logger.info("[%s] ✅ 已入库 | 总计=%d ERROR=%d(%.1f%%) ALARM=%d(%.1f%%)",
                    date_str, total, error, error_pct, alarm, alarm_pct)
        return True
    except Exception as e:
        logger.error("[%s] ❌ 入库失败: %s", date_str, e)
        conn.rollback()
        return False


# ============================================================
# 4. 主流程
# ============================================================
def main():
    parser = argparse.ArgumentParser(
        description="每日报警统计 — 按天循环统计三大类报警数及比例，写入 MySQL",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python daily_alarm_stats.py                              # 全量统计所有日期
  python daily_alarm_stats.py --start 2026-02-19 --end 2026-03-15
  python daily_alarm_stats.py --dates 2026-02-19,2026-02-20
  python daily_alarm_stats.py --force                      # 强制重新统计（覆盖已有数据）
  python daily_alarm_stats.py --quiet                      # 静默模式
        """,
    )
    parser.add_argument("--start", type=str, default=None, help="起始日期 YYYY-MM-DD")
    parser.add_argument("--end", type=str, default=None, help="结束日期 YYYY-MM-DD")
    parser.add_argument("--dates", type=str, default=None, help="逗号分隔的日期列表")
    parser.add_argument("--force", action="store_true", help="强制重新统计所有日期（覆盖已有数据）")
    parser.add_argument("--quiet", action="store_true", help="减少控制台输出")
    args = parser.parse_args()

    if args.quiet:
        logging.getLogger().setLevel(logging.WARNING)

    # ── 解析日期列表 ──
    date_list: list[str] = []
    if args.dates:
        date_list = [d.strip() for d in args.dates.split(",") if d.strip()]

    unique_dates = get_unique_dates(start=args.start, end=args.end, dates=date_list or None)
    if not unique_dates:
        logger.error("没有找到匹配的日期，退出。")
        sys.exit(1)

    logger.info("共发现 %d 个日期待处理 | 范围: %s ~ %s",
                len(unique_dates), unique_dates[0], unique_dates[-1])

    # ── 连接数据库 ──
    cfg = get_db_config()
    logger.info("连接数据库 %s@%s:%d/%s ...",
                cfg.user, cfg.host, cfg.port, cfg.database)
    try:
        conn = _get_connection()
    except Exception as e:
        logger.error("数据库连接失败: %s", e)
        sys.exit(1)

    try:
        ensure_table(conn)

        # 创建临时报告目录
        TMP_REPORT_DIR.mkdir(parents=True, exist_ok=True)

        total_dates = len(unique_dates)
        success_count = 0
        skip_count = 0
        fail_count = 0
        t_start = time.monotonic()

        for idx, date_str in enumerate(unique_dates, 1):
            progress = f"[{idx}/{total_dates}]"

            # 检查是否已存在（非 force 模式）
            if not args.force and date_already_exists(conn, date_str):
                logger.info("%s [%s] ⏭️  已存在，跳过", progress, date_str)
                skip_count += 1
                continue

            # 运行 extract_alarm_events.py
            output_path = TMP_REPORT_DIR / f"alarm_report_{date_str}.md"
            if not run_extract_for_date(date_str, output_path):
                fail_count += 1
                continue

            # 解析报告提取指标
            metrics = parse_report_metrics(output_path)
            if metrics is None:
                logger.error("%s [%s] ❌ 报告解析失败", progress, date_str)
                fail_count += 1
                continue

            # 入库
            if insert_daily_stats(conn, date_str, metrics):
                success_count += 1
            else:
                fail_count += 1

            # 每 10 天输出一次累计进度
            if idx % 10 == 0:
                elapsed = time.monotonic() - t_start
                logger.info("📊 累计进度 | 已处理 %d/%d | 成功=%d 失败=%d 跳过=%d | 耗时=%.0fs",
                            idx, total_dates, success_count, fail_count, skip_count, elapsed)

        elapsed_total = time.monotonic() - t_start
        logger.info("=" * 55)
        logger.info("✅ 全部完成！")
        logger.info("   总日期数: %d", total_dates)
        logger.info("   成功入库: %d", success_count)
        logger.info("   跳过已有: %d", skip_count)
        logger.info("   处理失败: %d", fail_count)
        logger.info("   总耗时:   %.1f 秒 (%.1f 分钟)", elapsed_total, elapsed_total / 60)

    finally:
        conn.close()

    # 清理临时报告
    if TMP_REPORT_DIR.exists():
        import shutil
        shutil.rmtree(TMP_REPORT_DIR, ignore_errors=True)
        logger.info("已清理临时报告目录")


if __name__ == "__main__":
    main()
