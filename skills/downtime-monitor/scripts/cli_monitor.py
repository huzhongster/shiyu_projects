#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
停线风险监控 CLI 入口 (L3 技能层)
==================================
用法:
    python cli_monitor.py --customer 理想 [--window-min 5] [--notify] [--date 20260722]

职责:
    1. 读客户配置 (含 monitor 映射: machine_id → line_id / 班次理论生产时间)；
    2. 取节拍 (L1 fetch_line_resources → takt_time_sec)；
    3. 取观察窗口内停机事件 + 当班累计 (L1 oee_downtime_events)；
       可选 InfluxDB 实时事件 (连接失败降级为仅 MySQL)；
    4. 风险评估 (L2 engine_downtime_risk)；
    5. 有告警时写产物 (L4 契约) + 追加 Markdown 告警日报；
       --notify 时调用统一通知服务 (短信/邮件/Webhook)。

退出码: 0=正常完成 (无论是否检出告警) 1=参数/数据错误。
是否有告警以 stdout 的 [ALERT] 行与产物 JSON 为准。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime, timedelta

_HERE = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.abspath(os.path.join(_HERE, "..", "..", ".."))
_SHARED = os.path.join(_PROJECT_ROOT, "skills", "_shared")
for _p in (_PROJECT_ROOT, _SHARED, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import aps_contract as contract  # noqa: E402
import aps_data_access as dao  # noqa: E402
from engine_downtime_risk import assess  # noqa: E402
from tools.aps_registry import get_customer_config, normalize_customer, supported_hint  # noqa: E402

logger = logging.getLogger("deepagent_plc.downtime_monitor")

MONITOR_MD_DIR = os.path.join(_PROJECT_ROOT, "log", "output", "monitor")

_LEVEL_CN = {"warning": "预警", "major": "重大", "severe": "严重失控", "critical": "严重"}


def _build_takt_map(customer: str, monitor_cfg: dict, db_name: str | None) -> dict[str, float]:
    """节拍映射: {line_id: takt_sec}，并按 machine_line_map 展开到 machine_id。"""
    lines = dao.fetch_line_resources(customer, db_name)
    takt_map: dict[str, float] = {}
    for ln in lines:
        lid = str(ln.get("line_id") or "")
        takt = float(ln.get("takt_time_sec") or 0)
        if lid and takt > 0:
            takt_map[lid] = takt
    # OEE 体系 machine_id → APS 体系 line_id 映射
    for machine_id, line_id in (monitor_cfg.get("machine_line_map") or {}).items():
        if line_id in takt_map:
            takt_map[machine_id] = takt_map[line_id]
    return takt_map


def _fetch_influx_events(window_min: int) -> list[dict]:
    """从 InfluxDB 取 MQTT 实时停机事件；不可用时降级返回空列表。"""
    try:
        influx_scripts = os.path.join(_PROJECT_ROOT, "skills", "influxdb-skill", "scripts")
        if influx_scripts not in sys.path:
            sys.path.insert(0, influx_scripts)
        from influx_client import get_client, INFLUXDB_ORG, INFLUXDB_BUCKET  # noqa: E402

        measurement = os.environ.get("DOWNTIME_INFLUX_MEASUREMENT", "downtime_events")
        flux = f'''
from(bucket: "{INFLUXDB_BUCKET}")
  |> range(start: -{window_min}m)
  |> filter(fn: (r) => r._measurement == "{measurement}")
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
'''
        client = get_client()
        tables = client.query_api().query(flux, org=INFLUXDB_ORG)
        events = []
        for table in tables:
            for rec in table.records:
                v = rec.values
                events.append({
                    "machine_id": v.get("machine_id") or v.get("line_id") or "",
                    "line_id": v.get("line_id") or "",
                    "start_time": rec.get_time().replace(tzinfo=None) if rec.get_time() else None,
                    "end_time": None if not v.get("duration_sec") else rec.get_time().replace(tzinfo=None),
                    "duration_min": (float(v["duration_sec"]) / 60.0) if v.get("duration_sec") else None,
                    "reason_detail": v.get("reason") or "",
                    "downtime_category": v.get("category") or "realtime",
                    "source": "influxdb",
                })
        logger.info("InfluxDB 实时停机事件: %d 条", len(events))
        return events
    except Exception as e:
        logger.warning("InfluxDB 不可用，降级为仅 MySQL | error=%s", e)
        return []


def _append_md_report(customer: str, label: str, result: dict, date_str: str) -> str:
    """追加 Markdown 告警日报，返回文件路径。"""
    os.makedirs(MONITOR_MD_DIR, exist_ok=True)
    path = os.path.join(MONITOR_MD_DIR, f"downtime_alerts_{date_str}.md")
    now_s = datetime.now().strftime("%H:%M:%S")
    lines = [f"\n## {now_s} | {label} | 最高等级: {result['summary']['worst_level']}\n"]
    for a in result["alerts"]:
        ongoing = "**进行中**" if a["ongoing"] else "已恢复"
        lines.append(
            f"- [{_LEVEL_CN.get(a['level'], a['level'])}] 工位 `{a['machine_id']}` "
            f"停机 {a['duration_sec']:.0f}s = 节拍 {a['ratio_pct']}% "
            f"(损失≈{a['lost_units']}件, {ongoing}) 原因: {a['reason'] or '未知'}\n"
            f"  - 处置: {a['action']}\n"
        )
    for s in result["shift_alerts"]:
        lines.append(
            f"- [班次累计-{_LEVEL_CN.get(s['level'], s['level'])}] `{s['machine_id']}` "
            f"{s['shift_name']} 累计停机 {s['total_downtime_min']:.0f}min "
            f"= 理论生产时间 {s['cum_pct']}%\n  - 处置: {s['action']}\n"
        )
    worst = result["summary"]["worst_level"]
    if worst in ("major", "severe", "critical"):
        lines.append(
            f"\n> **人工重排指引**: 确认停机影响后，可执行动态重排更新计划:\n"
            f"> `python skills/dynamic-reschedule/scripts/cli_reschedule.py "
            f"--customer {customer} --start <YYYY-MM-DD> --end <YYYY-MM-DD>`\n"
        )
    with open(path, "a", encoding="utf-8") as f:
        f.writelines(lines)
    return path


def run_monitor(
    customer_arg: str,
    window_min: int = 5,
    machine_id: str | None = None,
    date: str | None = None,
    notify: bool = False,
    use_influx: bool = True,
) -> dict:
    """监控主逻辑 (可被调度器直接 import 调用)。返回评估结果 dict。"""
    customer = normalize_customer(customer_arg)
    cfg = get_customer_config(customer_arg)
    if not customer or not cfg:
        raise ValueError(f"未知客户 '{customer_arg}'。当前支持：{supported_hint()}")

    db_name = cfg.get("db_config_name")
    monitor_cfg = cfg.get("monitor") or {}
    now = datetime.now()

    # 1. 节拍映射
    takt_map = _build_takt_map(customer, monitor_cfg, db_name)
    if not takt_map:
        raise RuntimeError("无有效节拍数据 (aps_line_resources.takt_time_sec 均为空)")

    # 2. 停机事件: MySQL + InfluxDB(降级容错)
    start_ts = (now - timedelta(minutes=window_min)).strftime("%Y-%m-%d %H:%M:%S")
    end_ts = now.strftime("%Y-%m-%d %H:%M:%S")
    events = dao.fetch_downtime_events(start_ts, end_ts, machine_id, True, db_name)
    if use_influx:
        events += _fetch_influx_events(window_min)

    # 3. 当班累计
    shift_stats = dao.fetch_shift_downtime_stats(now.strftime("%Y-%m-%d"), machine_id, db_name)
    planned_min = float(monitor_cfg.get("shift_planned_runtime_min") or 480)
    for st in shift_stats:
        st["planned_runtime_min"] = planned_min

    # 4. 评估
    result = assess(events, takt_map, shift_stats, now)
    result["meta_input"] = {
        "customer": customer, "label": cfg["label"],
        "window_min": window_min, "n_mysql_events": len(events),
    }

    # 5. 落地: 产物 + MD 日报 + 通知
    if result["alerts"] or result["shift_alerts"]:
        date_str = date or now.strftime("%Y%m%d")
        vpath = contract.write_artifact(
            stage=contract.STAGE_MONITOR, customer=customer,
            payload=result, upstream_ref=[], date=date_str,
        )
        result["artifact"] = vpath
        result["md_report"] = _append_md_report(customer, cfg["label"], result, date_str)

        if notify:
            from tools.notify_service import send_alert
            worst = result["summary"]["worst_level"]
            top = sorted(result["alerts"], key=lambda a: -a["ratio_pct"])[:3]
            detail = "; ".join(
                f"{a['machine_id']} 停机{a['duration_sec']:.0f}s({a['ratio_pct']}%节拍)" for a in top
            )
            result["notify_result"] = send_alert({
                "level": worst,
                "title": f"【停线风险-{_LEVEL_CN.get(worst, worst)}】{cfg['label']}",
                "message": (
                    f"{cfg['label']} 检出 {len(result['alerts'])} 条停线风险 "
                    f"(最高等级 {worst})。{detail}。"
                    f"详情见告警日报 {result['md_report']}"
                ),
                "dedup_key": f"downtime:{customer}:{worst}",
                "line": (top[0]["machine_id"] if top else ""),
            })
    return result


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)-5s | %(message)s")
    parser = argparse.ArgumentParser(description="产线停线风险监控")
    parser.add_argument("--customer", required=True, help="客户标识或中文关键词")
    parser.add_argument("--window-min", type=int, default=5, help="观察窗口分钟数，默认 5")
    parser.add_argument("--machine", default=None, help="仅监控指定设备/产线编号")
    parser.add_argument("--date", default="", help="产物业务日期 YYYYMMDD，默认今天")
    parser.add_argument("--notify", action="store_true", help="检出告警时发送短信/邮件/Webhook 通知")
    parser.add_argument("--no-influx", action="store_true", help="跳过 InfluxDB，仅用 MySQL")
    args = parser.parse_args()

    try:
        result = run_monitor(
            args.customer, args.window_min, args.machine,
            args.date or None, args.notify, not args.no_influx,
        )
    except (ValueError, RuntimeError) as e:
        print(f"[ERROR] {e}")
        sys.exit(1)

    s = result["summary"]
    if result["alerts"] or result["shift_alerts"]:
        print(f"[ALERT] 检出 {s['n_alerts']} 条单次停机告警 + {s['n_shift_alerts']} 条班次累计告警，"
              f"最高等级 {s['worst_level']}")
        print(f"[OK] 产物: {result.get('artifact')}")
        print(f"[OK] 日报: {result.get('md_report')}")
        print(json.dumps(result["alerts"], ensure_ascii=False, indent=2, default=str))
        sys.exit(0)
    print(f"[OK] 窗口内无停线风险 (评估事件 {s['n_events_evaluated']} 条)")
    sys.exit(0)


if __name__ == "__main__":
    main()
