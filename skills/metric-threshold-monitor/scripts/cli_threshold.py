#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
设备指标阈值告警 — CLI 编排入口 (L3)
======================================
规则管理（list/set/delete）+ 干跑检查（check，实时读取 InfluxDB 评估）。

用法示例：
  # 列表（可按设备/字段过滤）
  python skills/metric-threshold-monitor/scripts/cli_threshold.py --op list --device-id FS02
  python skills/metric-threshold-monitor/scripts/cli_threshold.py --op list --events

  # 设置规则（range 上下限）
  python skills/metric-threshold-monitor/scripts/cli_threshold.py --op set \
      --device-id FS02 --metric-field weld_current_a --upper 150 --lower 120

  # 设置规则（target 目标值，双向偏离）
  python skills/metric-threshold-monitor/scripts/cli_threshold.py --op set \
      --device-id FS02 --metric-field weld_current_a --mode target --target 135

  # 删除规则 / 干跑检查（实时取数评估）
  python skills/metric-threshold-monitor/scripts/cli_threshold.py --op delete --rule-id 1
  python skills/metric-threshold-monitor/scripts/cli_threshold.py --op check --device-id FS02 --metric-field weld_current_a

退出码：0=成功（check 命中告警时仍为 0，以 [ALERT] 行标识）。
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
logger = logging.getLogger("cli_threshold")

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
for _p in (
    str(_PROJECT_ROOT),
    str(_PROJECT_ROOT / "device_alarm"),
    str(Path(__file__).resolve().parent),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from engine_metric_threshold import evaluate  # noqa: E402
from metric_reader import fetch_metric_value  # noqa: E402
from seat_topology import SeatTopology  # noqa: E402


def _topo() -> SeatTopology:
    return SeatTopology()


def _validate_device_field(device_id: str, metric_field: str, force: bool) -> None:
    try:
        nid = _topo().normalize_device_id(device_id)
    except ValueError as e:
        print(f"[ERROR] {e}")
        sys.exit(2)
    if force:
        return
    candidates = set(_topo().get_station_key_fields(nid))
    try:
        from seat_device_query import SeatDeviceQuery
        for r in SeatDeviceQuery().query_device_latest(nid, "10m"):
            if isinstance(r.get("_value"), (int, float)):
                candidates.add(r["_field"])
    except Exception:  # noqa: BLE001 Influx 不可达时仅用拓扑字段
        pass
    if candidates and metric_field not in candidates:
        print(
            f"[ERROR] 指标字段 '{metric_field}' 不在设备 {nid} 已知字段中："
            f"{sorted(candidates)[:20]}（确认存在可用 --force 跳过）"
        )
        sys.exit(2)


def _require_rule() -> Dict[str, Any]:
    from device_alarm import threshold_repo

    rule_id = int(_ARGS.rule_id)
    rule = threshold_repo.get_rule(rule_id)
    if not rule:
        print(f"[ERROR] 规则 {rule_id} 不存在")
        sys.exit(2)
    return rule


def op_list() -> int:
    from device_alarm import threshold_repo

    if getattr(_ARGS, "events", False):
        data = threshold_repo.list_events(
            device_id=_ARGS.device_id, page=_ARGS.page, page_size=_ARGS.page_size
        )
        print(f"事件共 {data['total']} 条:")
        for e in data["items"]:
            flag = "[N]" if e["notified"] else "[ ]"
            print(
                f"  {flag} #{e['id']} {e['event_time']} {e['device_id']} "
                f"{e['metric_field']} {e['level']} dev={e['deviation_pct']}% "
                f"值={e['actual_value']}"
            )
        return 0

    data = threshold_repo.list_rules(
        device_id=_ARGS.device_id,
        metric_field=_ARGS.metric_field,
        enabled=_ARGS.enabled,
        page=_ARGS.page,
        page_size=_ARGS.page_size,
    )
    print(f"规则共 {data['total']} 条:")
    for r in data["items"]:
        mode = r["mode"]
        if mode == "range":
            bound = f"上限={r['upper_limit']} 下限={r['lower_limit']}"
        else:
            bound = f"目标={r['target_value']}"
        print(
            f"  #{r['id']} {r['device_id']}/{r['metric_field']} [{mode}] {bound} "
            f"{r['pct_warning']}/{r['pct_major']}/{r['pct_severe']}% "
            f"{'启用' if r['enabled'] else '停用'} {r.get('metric_label') or ''}"
        )
    return 0


def op_set() -> int:
    from device_alarm import threshold_repo

    mode = _ARGS.mode or "range"
    if mode == "range":
        if _ARGS.upper is None and _ARGS.lower is None:
            print("[ERROR] range 模式至少需要 --upper 或 --lower 之一")
            return 2
        if _ARGS.upper is not None and _ARGS.lower is not None and _ARGS.lower >= _ARGS.upper:
            print("[ERROR] --lower 必须小于 --upper")
            return 2
    else:
        if _ARGS.target is None:
            print("[ERROR] target 模式必须提供 --target")
            return 2

    _validate_device_field(_ARGS.device_id, _ARGS.metric_field, _ARGS.force)
    data: Dict[str, Any] = {
        "device_id": _topo().normalize_device_id(_ARGS.device_id),
        "metric_field": _ARGS.metric_field,
        "metric_label": _ARGS.label,
        "mode": mode,
        "pct_warning": _ARGS.pct_warning,
        "pct_major": _ARGS.pct_major,
        "pct_severe": _ARGS.pct_severe,
        "agg_fn": _ARGS.agg_fn,
        "window_sec": _ARGS.window_sec,
        "consecutive_required": _ARGS.consecutive,
    }
    if mode == "range":
        data.update(upper_limit=_ARGS.upper, lower_limit=_ARGS.lower)
    else:
        data.update(target_value=_ARGS.target, deviation_base=_ARGS.deviation_base)

    result = threshold_repo.create_rule(data)
    if not result["success"]:
        print(f"[ERROR] {result['error']}（可用 --rule-id 更新现有规则）")
        return 1
    rule = threshold_repo.get_rule(result["rule_id"])
    print(f"[OK] 规则已创建 #{rule['id']} {rule['device_id']}/{rule['metric_field']}")
    return 0


def op_delete() -> int:
    from device_alarm import threshold_repo

    rule = _require_rule()
    result = threshold_repo.delete_rule(int(_ARGS.rule_id))
    print(f"[OK] 规则 #{rule['id']} 已删除 (deleted={result['deleted']})")
    return 0


def run_check(device_id: str, metric_field: str) -> Dict[str, Any]:
    """干跑检查：实时读取 InfluxDB 并评估（可被调度器/外部 import 调用）。"""
    from device_alarm import threshold_repo

    rules = threshold_repo.list_rules(
        device_id=device_id, metric_field=metric_field, page_size=1
    )["items"]
    if not rules:
        return {"success": False, "error": f"设备 {device_id} 指标 {metric_field} 未配置规则"}
    rule = rules[0]
    fetched = fetch_metric_value(rule)
    result = evaluate(rule, fetched["value"])
    return {
        "success": True,
        "rule_id": rule["id"],
        "device_id": rule["device_id"],
        "metric_field": rule["metric_field"],
        "value": fetched["value"],
        "level": result["level"],
        "deviation_pct": result["deviation_pct"],
        "breach_side": result["breach_side"],
        "limit_value": result["limit_value"],
        "note": result.get("note"),
    }


def op_check() -> int:
    result = run_check(_ARGS.device_id, _ARGS.metric_field)
    if not result["success"]:
        print(f"[ERROR] {result['error']}")
        return 2
    r = result
    line = (
        f"[ALERT] {r['device_id']}/{r['metric_field']} 值={r['value']} "
        f"等级={r['level']} 偏离={r['deviation_pct']}% "
        f"侧={r['breach_side']} 阈值={r['limit_value']}"
        if r["level"] != "normal"
        else f"[OK] {r['device_id']}/{r['metric_field']} 值={r['value']} 等级={r['level']}"
    )
    print(line)
    if r.get("note"):
        print(f"  注: {r['note']}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    global _ARGS
    parser = argparse.ArgumentParser(description="设备指标阈值告警 CLI")
    parser.add_argument("--op", required=True, choices=["list", "set", "delete", "check"])
    parser.add_argument("--device-id")
    parser.add_argument("--metric-field")
    parser.add_argument("--rule-id", type=int)
    parser.add_argument("--mode", choices=["range", "target"])
    parser.add_argument("--upper", type=float)
    parser.add_argument("--lower", type=float)
    parser.add_argument("--target", type=float)
    parser.add_argument("--deviation-base", type=float)
    parser.add_argument("--pct-warning", type=float, default=10)
    parser.add_argument("--pct-major", type=float, default=20)
    parser.add_argument("--pct-severe", type=float, default=30)
    parser.add_argument("--agg-fn", choices=["last", "mean", "max", "min"], default="last")
    parser.add_argument("--window-sec", type=int, default=300)
    parser.add_argument("--consecutive", type=int, default=1)
    parser.add_argument("--label", help="指标中文名")
    parser.add_argument("--enabled", type=lambda s: None if s.lower() == "all" else s.lower() == "true",
                        default=None, help="list 过滤: true/false/all")
    parser.add_argument("--events", action="store_true", help="list 事件历史而非规则")
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--page-size", type=int, default=50)
    parser.add_argument("--force", action="store_true", help="跳过指标字段白名单校验")
    _ARGS = parser.parse_args(argv)

    handlers = {"list": op_list, "set": op_set, "delete": op_delete, "check": op_check}
    return handlers[_ARGS.op]()


if __name__ == "__main__":
    sys.exit(main())
