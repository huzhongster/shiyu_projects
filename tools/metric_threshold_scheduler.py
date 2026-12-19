#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
设备指标阈值告警轮询调度器
============================
内嵌在 server.py (FastAPI) 同进程中运行，随服务启停：

    from tools.metric_threshold_scheduler import (
        start_metric_threshold_scheduler, stop_metric_threshold_scheduler,
    )
    # startup:  start_metric_threshold_scheduler()   (METRIC_THRESHOLD_MONITOR_ENABLED=1 门控)
    # shutdown: stop_metric_threshold_scheduler()

行为：
  - APScheduler AsyncIOScheduler，interval 60s (METRIC_THRESHOLD_INTERVAL_SEC 可调)，
    max_instances=1 防重入，misfire_grace_time=30；
  - 每轮从 device_metric_thresholds 拉取 enabled=1 的规则，按
    (device_id, agg_fn, window_sec, bucket) 分组，同一组一次 InfluxDB 查询取多个字段
    （复用 skills/seat-device-query 的 SeatDeviceQuery），在 ThreadPoolExecutor
    （METRIC_THRESHOLD_MAX_WORKERS，默认 8）中并发执行，不阻塞事件循环；
  - 通知策略（engine.should_notify）：
      等级升级（normal→warning→major→severe）或同等级首次达到去抖阈值
      才通知；同等级持续越界去重；恢复/回落不通知。
    通知走 tools/notify_service.send_alert，支持规则级覆盖渠道/分组/节流窗口，
    另有 Redis 节流兜底（dedup_key=metric:{rule_id}:{level}）；
  - 每轮写入 device_metric_alarm_events（含未通知的评估记录）并推进
    device_metric_threshold_state（last_level/breach_streak/error_count）；
  - 单规则错误隔离：取数失败仅累加该规则 error_count，不拖垮整轮。

环境变量：
  METRIC_THRESHOLD_MONITOR_ENABLED  1 启用（默认 0）
  METRIC_THRESHOLD_INTERVAL_SEC     轮询间隔秒（默认 60）
  METRIC_THRESHOLD_MAX_WORKERS      线程池上限（默认 8）
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

logger = logging.getLogger("deepagent_plc.metric_threshold_scheduler")

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
# 技能层依赖不再注入 skills 路径（P1-5）；db_schema 已在项目顶层
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from db_schema import default_bucket  # noqa: E402

LEVEL_ORDER = {"normal": 0, "warning": 1, "major": 2, "severe": 3, "critical": 3}

_scheduler: Any = None
_executor: ThreadPoolExecutor | None = None


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    if _executor is None:
        max_workers = max(1, min(int(os.environ.get("METRIC_THRESHOLD_MAX_WORKERS", "8")), 32))
        _executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="metric-alarm"
        )
    return _executor


def _build_message(rule: Dict[str, Any], result: Dict[str, Any], value: float) -> str:
    device = rule["device_id"]
    field = rule.get("metric_label") or rule["metric_field"]
    side_map = {"above": "高于", "below": "低于"}
    side = side_map.get(result.get("breach_side"), "")
    limit = result.get("limit_value")
    return (
        f"设备 {device} 指标「{field}」当前值 {value}{side}阈值 {limit}，"
        f"偏离 {result['deviation_pct']}%"
        f"（≥{rule.get('pct_warning', 10)}% 预警 / ≥{rule.get('pct_major', 20)}% 较重"
        f" / ≥{rule.get('pct_severe', 30)}% 严重）。"
    )


def _record_fetch_error(rule: Dict[str, Any], err: str) -> None:
    """单规则取数失败：累加 error_count，不中断其它规则。"""
    from device_alarm import threshold_repo

    rule_id = rule["id"]
    state = threshold_repo.get_state(rule_id) or {}
    ec = int(state.get("error_count") or 0) + 1
    threshold_repo.upsert_state(
        rule_id,
        error_count=ec,
        last_error=str(err)[:255],
        last_eval_at=_now_str(),
    )
    logger.warning("规则 %s 取数失败(%d): %s", rule_id, ec, err)


def _process_rule(rule: Dict[str, Any], value: float) -> bool:
    """单规则：评估 → 状态推进 → 按需通知 → 事件落库。

    Returns:
        True 表示本轮触发了通知。
    """
    from device_alarm import threshold_repo
    from core.skill_bridge import evaluate, should_notify
    from tools.notify_service import send_alert

    rule_id = rule["id"]
    state = threshold_repo.get_state(rule_id)
    prev_level = (state or {}).get("last_level") or "normal"
    prev_streak = int((state or {}).get("breach_streak") or 0)

    result = evaluate(rule, value)
    new_level = result["level"]

    if new_level == "normal":
        # 恢复正常：复位运行态，不通知（notify_on_recover 默认关闭）
        threshold_repo.upsert_state(
            rule_id,
            last_level="normal", breach_streak=0,
            last_eval_value=value, last_deviation_pct=0.0,
            last_eval_at=_now_str(), error_count=0, last_error=None,
        )
        return False

    new_streak = prev_streak + 1
    should, reason = should_notify(prev_level, new_level, new_streak, rule)

    notified = 0
    notify_result: Dict[str, Any] | None = None
    if should:
        title = (
            f"【{new_level}】{rule['device_id']} "
            f"{rule.get('metric_label') or rule['metric_field']} 越界告警"
        )
        message = _build_message(rule, result, value)
        event: Dict[str, Any] = {
            "level": new_level,
            "title": title,
            "message": message,
            "dedup_key": f"metric:{rule_id}:{new_level}",
            "device_id": rule["device_id"],
            "metric_field": rule["metric_field"],
        }
        # 规则级覆盖：渠道 / 分组 / 节流窗口
        if rule.get("notify_channels"):
            event["channels"] = rule["notify_channels"]
        if rule.get("notify_groups"):
            event["groups"] = rule["notify_groups"]
        if rule.get("throttle_sec"):
            event["throttle_seconds"] = int(rule["throttle_sec"])
        try:
            notify_result = send_alert(event)
            notified = 1 if notify_result.get("sent") else 0
            logger.info(
                "规则 %s 等级 %s→%s 已通知 sent=%s throttled=%s reason=%s",
                rule_id, prev_level, new_level,
                notify_result.get("sent"), notify_result.get("throttled"), reason,
            )
        except Exception as e:  # noqa: BLE001 通知失败隔离
            logger.exception("规则 %s 通知异常: %s", rule_id, e)
            notify_result = {"sent": False, "error": str(e)}

    try:
        threshold_repo.insert_event({
            "rule_id": rule_id,
            "device_id": rule["device_id"],
            "metric_field": rule["metric_field"],
            "level": new_level,
            "prev_level": prev_level,
            "actual_value": value,
            "limit_value": result.get("limit_value"),
            "breach_side": result.get("breach_side"),
            "deviation_pct": result["deviation_pct"],
            "title": title if should else None,
            "message": message if should else None,
            "notified": notified,
            "notify_result": notify_result,
            "event_time": _now_str(),
        })
    except Exception as e:  # noqa: BLE001 事件落库失败不中断
        logger.exception("规则 %s 事件落库失败: %s", rule_id, e)

    threshold_repo.upsert_state(
        rule_id,
        last_level=new_level, breach_streak=new_streak,
        last_eval_value=value, last_deviation_pct=result["deviation_pct"],
        last_eval_at=_now_str(),
        last_notified_at=_now_str() if notified else None,
        error_count=0, last_error=None,
    )
    return bool(notified)


def _process_device_group(key: Tuple[str, str, int, str], rules: List[Dict[str, Any]]) -> int:
    """按 (device_id, agg_fn, window_sec, bucket) 分组：一次 InfluxDB 查询多个字段。"""
    from device_alarm import metric_reader

    device_id, agg_fn, window_sec, bucket = key
    fields = [r["metric_field"] for r in rules]
    try:
        values = metric_reader.fetch_device_fields(
            device_id, fields, agg_fn=agg_fn, window_sec=window_sec, bucket=bucket
        )
    except Exception as e:  # noqa: BLE001 整组取数失败 → 逐规则计错
        for rule in rules:
            _record_fetch_error(rule, str(e))
        return 0

    notified_count = 0
    for rule in rules:
        v = values.get(rule["metric_field"])
        if v is None:
            _record_fetch_error(rule, f"字段 {rule['metric_field']} 在窗口内无数据")
            continue
        try:
            if _process_rule(rule, v):
                notified_count += 1
        except Exception as e:  # noqa: BLE001 单规则异常隔离
            logger.exception("规则 %s 处理异常: %s", rule["id"], e)
            _record_fetch_error(rule, f"处理异常: {e}")
    return notified_count


async def _threshold_job() -> Dict[str, int]:
    """一轮巡检：拉取启用规则 → 分组 → 线程池并发取数评估。"""
    from device_alarm import threshold_repo

    stats = {"groups": 0, "rules": 0, "notified": 0}
    try:
        rules = threshold_repo.list_enabled_rules()
    except Exception as e:  # noqa: BLE001
        logger.warning("拉取启用规则失败: %s", e)
        return stats
    if not rules:
        return stats

    groups: Dict[Tuple[str, str, int, str], List[Dict[str, Any]]] = {}
    for rule in rules:
        key = (
            rule["device_id"],
            rule.get("agg_fn") or "last",
            int(rule.get("window_sec") or 300),
            rule.get("bucket") or default_bucket(),
        )
        groups.setdefault(key, []).append(rule)

    stats["groups"] = len(groups)
    stats["rules"] = len(rules)

    loop = asyncio.get_running_loop()
    results = await asyncio.gather(*[
        loop.run_in_executor(_get_executor(), _process_device_group, key, grp)
        for key, grp in groups.items()
    ])
    stats["notified"] = sum(results)
    logger.info(
        "指标阈值巡检完成 | groups=%d rules=%d notified=%d",
        stats["groups"], stats["rules"], stats["notified"],
    )
    return stats


def run_once() -> Dict[str, int]:
    """同步执行一轮巡检（供 CLI / 手动测试 / 开机补偿调用）。"""
    return asyncio.run(_threshold_job())


def start_metric_threshold_scheduler() -> bool:
    """启动轮询调度器。返回是否实际启动。

    门控：环境变量 METRIC_THRESHOLD_MONITOR_ENABLED=1 才启动（默认关闭）。
    """
    global _scheduler
    if os.environ.get("METRIC_THRESHOLD_MONITOR_ENABLED", "0") != "1":
        logger.info("指标阈值监控调度器未启用 (METRIC_THRESHOLD_MONITOR_ENABLED != 1)")
        return False
    if _scheduler is not None:
        return True

    try:
        from apscheduler.schedulers.asyncio import AsyncIOScheduler
    except ImportError:
        logger.error("未安装 apscheduler，请执行: pip install 'apscheduler>=3.10,<4'")
        return False

    interval = max(10, int(os.environ.get("METRIC_THRESHOLD_INTERVAL_SEC", "60")))
    _scheduler = AsyncIOScheduler()
    _scheduler.add_job(
        _threshold_job,
        trigger="interval",
        seconds=interval,
        id="metric_threshold_monitor",
        max_instances=1,
        misfire_grace_time=30,
        coalesce=True,
    )
    _scheduler.start()
    logger.info(
        "指标阈值监控调度器已启动 | interval=%ds max_workers=%s",
        interval, os.environ.get("METRIC_THRESHOLD_MAX_WORKERS", "8"),
    )
    return True


def stop_metric_threshold_scheduler() -> None:
    """停止调度器与线程池（server shutdown 时调用）。"""
    global _scheduler, _executor
    if _scheduler is not None:
        try:
            _scheduler.shutdown(wait=False)
            logger.info("指标阈值监控调度器已停止")
        except Exception as e:  # noqa: BLE001
            logger.warning("指标阈值监控调度器停止异常: %s", e)
        _scheduler = None
    if _executor is not None:
        try:
            _executor.shutdown(wait=False)
        except Exception:  # noqa: BLE001
            pass
        _executor = None


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stats = run_once()
    print(f"巡检完成: {stats}")
