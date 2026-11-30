#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长城压铸 —— 按条件删除时序数据（默认只预演）。

InfluxDB 2.x 的删除是**物理删除**（无法回滚），所以本脚本：

1. 默认 ``--dry-run``：先把要删的行数算出来给你看；
2. 真正执行必须给 ``--yes``；
3. ``--start`` 与 ``--stop`` **都必填**（InfluxDB 不允许无限区间的 delete）；
4. 至少给一个收窄条件（``--device`` / ``--param`` / ``--measurement``），
   拒绝「一句话清库」。

示例
----
    # 预演：删掉某点位 8 月 1 日白天的数据
    python3 delete_data.py --device SP-YZ-JQ0443 --param PW_T_CYC \\
        --start 2026-08-01T08:00:00+08:00 --stop 2026-08-01T20:00:00+08:00

    # 真删
    python3 delete_data.py --device SP-YZ-JQ0443 --param PW_T_CYC \\
        --start 2026-08-01T08:00:00+08:00 --stop 2026-08-01T20:00:00+08:00 --yes

    # 删拒收表里某个 reason 的记录
    python3 delete_data.py --measurement equipment_ts_reject --reason invalid_value \\
        --start 2026-08-01 --stop 2026-08-02 --yes
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parents[1] / "_shared"))

import cc_dict                                                   # noqa: E402
from cc_env import get_client, influx_settings, redact            # noqa: E402
from cc_influx_client import (                                    # noqa: E402
    _primary_field, check_device, check_param, one_record, to_rfc3339)

TZ_UTC8 = timezone(timedelta(hours=8))


def _iso_z(rfc: str) -> Optional[datetime]:
    """RFC3339 → datetime(UTC)。``now()`` 这种相对值这里不支持（删除必须可复现）。"""
    if rfc.strip() in ("now()", "now"):
        return None
    s = rfc.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(s).astimezone(timezone.utc)
    except ValueError:
        return None


def count_rows(client, conf: Dict[str, Any], flux_filter: str) -> Optional[int]:
    """统计命中行数。

    坑：早先这里写死 ``_field == "paramValue"``，于是对 ``changcheng_line_ts_1m``
    （字段是 ``paramMean`` / ``sampleCount``）永远显示「命中 0 行」，
    预演结果骗人，真删时反而会把整段删掉。现在改成按 measurement 自动探测
    主字段（``paramValue`` → ``rawValue`` → 第一个数值字段）。
    """
    base = (f'from(bucket: "{conf["bucket"]}") |> range(start: {conf["start"]}, '
            f'stop: {conf["stop"]}) |> filter(fn: (r) => {flux_filter}) ')
    fld = _primary_field(client, conf["bucket"], conf["measurement"] or "", base)
    conf["field"] = fld
    if fld:
        base += f'|> filter(fn: (r) => r._field == "{fld}") '
    flux = (base + '|> count() |> keep(columns: ["_value"]) |> group() |> sum() '
            '|> keep(columns: ["_value"])')
    try:
        rec = one_record(client, flux)
    except Exception:                              # noqa: BLE001
        return None
    return int((rec or {}).get("_value") or 0)


def build_predicate(client, conf: Dict[str, Any]) -> Dict[str, Any]:
    """构造删除条件。返回 ``{predicate, flux_filter, parts, rows, field, warnings}``。

    两个语法千万别混：

    * ``flux_filter`` —— 给 ``count_rows`` 数行用的 **Flux** 表达式：
      ``r.deviceId == "SP-..."``；
    * ``predicate`` —— 交给 ``delete_api().delete()`` 的 **Delete predicate**：
      ``_measurement="equipment_ts" AND deviceId="SP-..."``。

    踩过的坑：早先把 Flux 那套直接传给了 delete_api，服务端报
    ``invalid request; error parsing request json: invalid operator "." at position: 1``
    —— 因为 predicate 里不允许出现 ``.``。
    """
    terms: List[Tuple[str, str]] = []

    if conf["measurement"]:
        terms.append(("_measurement", conf["measurement"]))
    if conf["device"]:
        terms.append(("deviceId", conf["device"]))
    if conf["param"]:
        terms.append(("paramCode", conf["param"]))
    if conf["data_type"]:
        terms.append(("dataType", conf["data_type"]))
    if conf["reason"]:
        terms.append(("reason", conf["reason"]))

    if not terms:
        raise ValueError("至少给一个收窄条件（--device / --param / --measurement / --reason）")

    # 只有 measurement 条件 = 整表清空，额外警告
    if conf["measurement"] and len(terms) == 1:
        warnings = ["⚠️ 本次只按 measurement 过滤 = 整表清空该时间区间，"
                    "请务必确认 --start/--stop。"]
    else:
        warnings = []

    predicate = " AND ".join(f'{k}="{v}"' for k, v in terms)
    flux_filter = " and ".join(f'r.{k} == "{v}"' for k, v in terms)
    rows = count_rows(client, conf, flux_filter)
    return {"predicate": predicate, "flux_filter": flux_filter,
            "parts": [p for p in predicate.split(" AND ")], "rows": rows,
            "field": conf.get("field"), "warnings": warnings}


def main(argv: Optional[List[str]] = None) -> int:
    st = influx_settings()
    ap = argparse.ArgumentParser(
        prog="delete_data.py",
        description="长城压铸时序数据按条件删除（默认预演，物理删除不可回滚）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument("--device", "--deviceId", dest="device", default=None)
    ap.add_argument("--param", "--paramCode", dest="param", default=None)
    ap.add_argument("--data-type", default=None, help="dataType，例如 ANALOG / SWITCH")
    ap.add_argument("--reason", default=None, help="仅拒收表：reason 取值")
    ap.add_argument("--measurement", default=None,
                    help=f"默认 {st.measurement}；拒收表是 {st.reject_measurement}")
    ap.add_argument("--bucket", default=None, help=f"默认 {st.bucket}")
    ap.add_argument("--start", required=True, help="起始时间（必填）：2026-08-01 / RFC3339")
    ap.add_argument("--stop", required=True, help="结束时间（必填）")
    ap.add_argument("--yes", action="store_true", help="确认执行（否则只预演）")
    ap.add_argument("--json", action="store_true", help="JSON 输出")
    args = ap.parse_args(argv)

    try:
        start = to_rfc3339(args.start)
        stop = to_rfc3339(args.stop)
    except ValueError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2
    if start in ("now()", "now") or stop in ("now()", "now"):
        print("[ERROR] 删除必须给出确定的时间边界，不支持 now()（要可复现、可审计）。",
              file=sys.stderr)
        return 2
    ds, de = _iso_z(start), _iso_z(stop)
    if ds is None or de is None:
        print("[ERROR] 时间解析失败，请用 2026-08-01 或 2026-08-01T08:00:00+08:00 格式。",
              file=sys.stderr)
        return 2
    if de <= ds:
        print("[ERROR] --stop 必须晚于 --start。", file=sys.stderr)
        return 2

    conf: Dict[str, Any] = {
        "bucket": args.bucket or st.bucket,
        "measurement": args.measurement or st.measurement,
        "start": start,
        "stop": stop,
        "device": check_device(args.device),
        "param": check_param(args.param),
        "data_type": args.data_type,
        "reason": args.reason,
    }

    print(f"# {st.url} · org={st.org} · token={redact(st.token)}", file=sys.stderr)
    client = get_client()
    try:
        info = build_predicate(client, conf)
        plan = {
            "bucket": conf["bucket"],
            "measurement": conf["measurement"],
            "start": start,
            "stop": stop,
            "predicate": info["predicate"],
            "wouldDeleteRows": info["rows"],
            "warnings": info["warnings"],
            "executed": False,
        }

        if not args.yes:
            if args.json:
                print(json.dumps(plan, ensure_ascii=False, indent=2))
            else:
                print("[预演] 将**物理删除**以下范围内的数据：")
                for k in ("bucket", "measurement", "start", "stop", "predicate"):
                    print(f"  {k:18} {plan[k]}")
                print(f"  {'命中(' + str(info.get('field') or '?') + ')':18} "
                      f"{info['rows']} 行")
                for w in info["warnings"]:
                    print(f"\n> {w}")
                print("\n物理删除不可回滚。确认请加 --yes。")
            return 0

        if info["rows"] == 0:
            print("命中 0 行，无需删除。")
            return 0

        client.delete_api().delete(ds, de, info["predicate"],
                                   bucket=conf["bucket"], org=st.org)
        plan["executed"] = True
        print(json.dumps(plan, ensure_ascii=False, indent=2) if args.json else
              f"已提交删除：{info['rows']} 行（predicate: {info['predicate']}）\n"
              f"提示：InfluxDB 删除是异步落盘的，立刻查询可能仍能看到少量残留，稍后复查即正常。")
        return 0
    except ValueError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2
    except Exception as exc:                       # noqa: BLE001
        print(f"[ERROR] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        try:
            client.close()
        except Exception:                          # noqa: BLE001
            pass


if __name__ == "__main__":
    raise SystemExit(main())
