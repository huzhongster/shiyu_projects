# -*- coding: utf-8 -*-
"""
设备指标阈值告警 — 数据模型（表结构与初始化）
================================================
三张表：
  device_metric_thresholds       规则主表（用户手动配置的告警阈值）
  device_metric_threshold_state  运行态（每规则一行，调度器写入，升级去重依据）
  device_metric_alarm_events     告警事件历史（供 API 查询与报表）

初始化沿用 db_archive.init_tables 的模式：模块内幂等执行，
首次启动数据库未就绪时静默失败，后续由 server 启动钩子再次调用。
"""

from __future__ import annotations

import logging

from core.config_manager import get_connection

logger = logging.getLogger("deepagent_plc.threshold_models")

# ── 规则主表 ──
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


CREATE_THRESHOLDS_TABLE = _gtd("device_metric_thresholds")
# ── 运行态表 ──
CREATE_STATE_TABLE = _gtd("device_metric_threshold_state")
# ── 告警事件历史表 ──
CREATE_EVENTS_TABLE = _gtd("device_metric_alarm_events")
def init_threshold_tables() -> None:
    """初始化三张阈值告警表（幂等，可重复调用）。

    对存量库执行轻量迁移：
      - 若 device_metric_thresholds 缺 bucket 列 → ALTER TABLE ADD COLUMN
      - 若唯一键仍是旧的 (tenant_id, device_id, metric_field) 三列
        → 删除旧索引并按含 bucket 的四列重建

    失败时仅记录 warning，不阻断服务启动（数据库可能尚未就绪，
    与 db_archive.init_tables 行为一致）。
    """
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(CREATE_THRESHOLDS_TABLE)
            cur.execute(CREATE_STATE_TABLE)
            cur.execute(CREATE_EVENTS_TABLE)
            _migrate_thresholds_table(cur)
        conn.commit()
        logger.info("阈值告警三表初始化完成")
    except Exception as e:  # noqa: BLE001
        logger.warning("阈值告警表初始化失败（稍后重试）: %s", e)
    finally:
        conn.close()


def _migrate_thresholds_table(cur) -> None:
    """幂等迁移：为存量库补充 bucket 列并重建含 bucket 的唯一键。"""
    # 1) 检查是否已有 bucket 列
    cur.execute(
        """
        SELECT COUNT(*) FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = 'device_metric_thresholds'
          AND COLUMN_NAME = 'bucket'
        """
    )
    has_bucket = cur.fetchone()[0] > 0
    if not has_bucket:
        cur.execute(
            "ALTER TABLE device_metric_thresholds "
            "ADD COLUMN bucket VARCHAR(64) NOT NULL DEFAULT 'seat_line_data' "
            "COMMENT 'InfluxDB bucket（seat_line_data=座椅焊装线, seat_rail_line_data=第二排骨架线）' "
            "AFTER measurement"
        )
        logger.info("device_metric_thresholds 已补充 bucket 列")

    # 2) 检查唯一键是否已含 bucket（旧索引名 uk_rule 存在且为三列）
    cur.execute(
        """
        SELECT COUNT(*) FROM information_schema.STATISTICS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = 'device_metric_thresholds'
          AND INDEX_NAME = 'uk_rule'
          AND COLUMN_NAME = 'bucket'
        """
    )
    idx_has_bucket = cur.fetchone()[0] > 0
    if not idx_has_bucket:
        cur.execute("ALTER TABLE device_metric_thresholds DROP INDEX uk_rule")
        cur.execute(
            "ALTER TABLE device_metric_thresholds "
            "ADD UNIQUE KEY uk_rule (tenant_id, device_id, metric_field, bucket)"
        )
        logger.info("device_metric_thresholds 唯一键已升级为含 bucket 的四列索引")
