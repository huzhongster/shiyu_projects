#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长城压铸时序 CSV —— 数据画像（Profiling）。

单遍流式扫描 ``data/changcheng_data.csv``（65 MB / 21.3 万行），产出
``tmp/profile_report.json`` 与控制台表格，回答「这份数据到底长什么样」：

- 总行数 / 有效行 / 坏行（按原因分类）
- 设备清单及其 dId↔device_id↔device_name 是否严格 1:1
- 点位清单（78 个）与逐序列统计：条数、distinct、min/max/mean、
  采样间隔 p50/p95、时间跨度
- 时间范围（北京时间与 epoch 毫秒）、覆盖的自然日
- 重复主键 ``(dId, pId, collectTime)`` 数量
- 哨兵/恒定列体检：``numberValue`` / ``errorFlag`` / ``geoValue`` /
  ``timeValue`` / ``tId`` / ``mId``
- ``errorValue`` 与 ``pValue`` 的差异比例（证明该用哪一列）
- 命中「无效值」标记（默认 ``-1e7``）的条数

用法::

    python3 mqtt_project/profile_csv.py
    python3 mqtt_project/profile_csv.py --input data/changcheng_data.csv --json-only
    python3 mqtt_project/profile_csv.py --no-hash          # 跳过 SHA-256 加速
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

# 允许以脚本方式直接运行（脚本目录加入 sys.path）
sys.path.insert(0, str(Path(__file__).resolve().parent))

from paths import Paths                                        # noqa: E402
from ts_common import (                                        # noqa: E402
    CSV_COLUMNS, DEFAULT_INVALID_VALUES, BadRow, BuildOptions, Counter,
    build_event, is_sentinel_number, iter_csv_rows, load_json, ms_to_local_text,
    ms_to_local_text_ms, now_utc8_text, percentile, safe_table_name, save_json,
    setup_logging, sha256_file, verify_header,
)

LOG = setup_logging("INFO")


# ---------------------------------------------------------------------------
# 单序列累加器
# ---------------------------------------------------------------------------
class SeriesAcc:
    """一个 (设备, 点位) 序列的流式统计。"""

    __slots__ = (
        "device_id", "device_name", "d_id", "param_code", "property_name",
        "count", "bad", "invalid_marker", "distinct", "vmin", "vmax", "vsum",
        "first_ms", "last_ms", "timestamps", "raw_pvalue_diff",
    )

    def __init__(self, device_id: str, param_code: str) -> None:
        self.device_id = device_id
        self.device_name = ""
        self.d_id = ""
        self.param_code = param_code
        self.property_name = ""
        self.count = 0
        self.bad = 0
        self.invalid_marker = 0
        self.distinct: set = set()
        self.vmin: Optional[float] = None
        self.vmax: Optional[float] = None
        self.vsum = 0.0
        self.first_ms: Optional[int] = None
        self.last_ms: Optional[int] = None
        self.timestamps: List[int] = []
        self.raw_pvalue_diff = 0

    def push(self, event, raw_pvalue: str) -> None:
        self.count += 1
        self.device_name = event.device_name or self.device_name
        self.d_id = event.src_device_id or self.d_id
        self.property_name = event.property_name or self.property_name
        v = event.value
        self.vsum += v
        self.vmin = v if self.vmin is None else min(self.vmin, v)
        self.vmax = v if self.vmax is None else max(self.vmax, v)
        if len(self.distinct) < 100_000:
            self.distinct.add(v)
        self.first_ms = event.ts_ms if self.first_ms is None else min(self.first_ms, event.ts_ms)
        self.last_ms = event.ts_ms if self.last_ms is None else max(self.last_ms, event.ts_ms)
        self.timestamps.append(event.ts_ms)
        if event.quality != "good":
            self.invalid_marker += 1
        try:
            if abs(float(raw_pvalue) - v) > 1e-9:
                self.raw_pvalue_diff += 1
        except (TypeError, ValueError):
            pass

    def summary(self) -> Dict[str, Any]:
        self.timestamps.sort()
        gaps = [
            b - a for a, b in zip(self.timestamps, self.timestamps[1:])
            if b > a
        ]
        p50 = percentile(gaps, 50)
        p95 = percentile(gaps, 95)
        return {
            "deviceId": self.device_id,
            "deviceName": self.device_name,
            "dId": self.d_id,
            "paramCode": self.param_code,
            "propertyName": self.property_name,
            "count": self.count,
            "distinct": len(self.distinct),
            "min": self.vmin,
            "max": self.vmax,
            "mean": round(self.vsum / self.count, 6) if self.count else None,
            "firstTsMs": self.first_ms,
            "lastTsMs": self.last_ms,
            "firstTsLocal": ms_to_local_text(self.first_ms) if self.first_ms else None,
            "lastTsLocal": ms_to_local_text(self.last_ms) if self.last_ms else None,
            "spanHours": round((self.last_ms - self.first_ms) / 3_600_000, 3)
            if self.first_ms and self.last_ms else None,
            "intervalP50Ms": p50,
            "intervalP95Ms": p95,
            "intervalMaxMs": max(gaps) if gaps else None,
            "gapsOver5xP50": sum(1 for g in gaps if p50 and g > 5 * p50),
            "invalidMarker": self.invalid_marker,
            "pValueDiffers": self.raw_pvalue_diff,
        }


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def profile(csv_path: Path, *, options: BuildOptions, do_hash: bool,
            limit: Optional[int]) -> Dict[str, Any]:
    header = verify_header(csv_path)
    LOG.info("表头校验通过：%d 列", len(header))

    series: Dict[str, SeriesAcc] = {}
    device_rows = Counter()
    device_names: Dict[str, Dict[str, str]] = defaultdict(dict)
    seen_keys: set = set()
    dup_samples: List[Dict[str, Any]] = []

    rows = 0
    bad = Counter()
    bad_samples: List[Dict[str, str]] = []
    days = Counter()

    invalid_hits = Counter()
    sentinel_number_value = 0
    error_flag_values = Counter()
    geo_value_values = Counter()
    time_value_values = Counter()
    tid_mid_values = Counter()
    value_source_used = Counter()

    ts_min: Optional[int] = None
    ts_max: Optional[int] = None

    for idx, row in iter_csv_rows(csv_path, limit=limit):
        rows += 1
        device_id = (row.get("device_id") or "").strip()
        param_code = (row.get("pId") or "").strip()
        device_rows.add(device_id)
        if device_id:
            device_names[device_id][row.get("dId") or ""] = (row.get("device_name") or "").strip()

        # 恒定列体检（不依赖事件是否合法）
        if is_sentinel_number(row.get("numberValue")):
            sentinel_number_value += 1
        error_flag_values.add(row.get("errorFlag"))
        geo_value_values.add("<empty>" if not (row.get("geoValue") or "").strip()
                             else row.get("geoValue"))
        time_value_values.add(row.get("timeValue"))
        tid_mid_values.add((row.get("tId") or "", row.get("mId") or ""))

        try:
            event = build_event(row, options=options)
        except BadRow as exc:
            bad.add(exc.reason)
            if len(bad_samples) < 10:
                bad_samples.append({"line": idx, "reason": exc.reason, "detail": exc.detail})
            key = f"{device_id}|{param_code}"
            if key in series:
                series[key].bad += 1
            continue

        value_source_used.add(event.value_source)
        if event.quality != "good":
            invalid_hits.add(f"{device_id}|{param_code}")

        ts_min = event.ts_ms if ts_min is None else min(ts_min, event.ts_ms)
        ts_max = event.ts_ms if ts_max is None else max(ts_max, event.ts_ms)
        days.add(ms_to_local_text(event.ts_ms, "%Y-%m-%d"))

        # 重复主键检测
        raw_key = (
            (row.get("dId") or "").strip(),
            param_code,
            (row.get("collectTime") or "").strip(),
        )
        if raw_key in seen_keys:
            if len(dup_samples) < 10:
                dup_samples.append({
                    "line": idx, "dId": raw_key[0], "pId": raw_key[1],
                    "collectTime": raw_key[2],
                })
        else:
            seen_keys.add(raw_key)

        acc = series.get(event.key)
        if acc is None:
            acc = series[event.key] = SeriesAcc(event.device_id, event.param_code)
        acc.push(event, row.get("pValue") or "")

    total = len(seen_keys)
    duplicates = rows - bad.total() - total

    points = sorted((acc.summary() for acc in series.values()),
                    key=lambda d: (d["deviceId"], d["paramCode"]))

    report: Dict[str, Any] = {
        "_meta": {
            "generated_by": "mqtt_project/profile_csv.py",
            "generated_at": now_utc8_text(),
            "source_file": str(csv_path),
            "source_bytes": csv_path.stat().st_size,
            "source_sha256": sha256_file(csv_path) if do_hash else None,
            "description": "长城汽车压铸设备时序 CSV 数据画像报告",
        },
        "options": {
            "valueSource": options.value_source,
            "roundMs": options.round_ms,
            "invalidValues": list(options.invalid_values),
            "limit": limit,
        },
        "header": list(header),
        "totals": {
            "rows": rows,
            "valid": rows - bad.total(),
            "invalid": bad.total(),
            "distinctSeries": len(series),
            "distinctDevices": len(device_rows),
            "duplicatePrimaryKeys": duplicates,
            "duplicateRatio": round(duplicates / rows, 6) if rows else 0.0,
        },
        "timeRange": {
            "minTsMs": ts_min,
            "maxTsMs": ts_max,
            "minLocal": ms_to_local_text_ms(ts_min) if ts_min else None,
            "maxLocal": ms_to_local_text_ms(ts_max) if ts_max else None,
            "spanHours": round((ts_max - ts_min) / 3_600_000, 3) if ts_min and ts_max else None,
            "daysCovered": sorted(days.keys()),
            "rowsPerDay": {d: days[d] for d in sorted(days)},
        },
        "devices": [
            {
                "deviceId": dev,
                "deviceName": next(iter(device_names[dev].values()), ""),
                "dIdList": [k for k in device_names[dev] if k],
                "bIdToDeviceIdRatioOk": len([k for k in device_names[dev] if k]) == 1,
                "rows": device_rows[dev],
                "points": sum(1 for p in points if p["deviceId"] == dev),
                "suggestedSeriesName": safe_table_name(dev),
            }
            for dev in sorted(device_rows, key=lambda k: -device_rows[k])
        ],
        "columnsHealth": {
            "numberValue": {
                "alwaysFloat32MinSentinel": sentinel_number_value == rows,
                "sentinelRows": sentinel_number_value,
                "verdict": "不可用（恒为 float32 最小值 -3.4028235e38）",
            },
            "errorFlag": {
                "distinctValues": dict(error_flag_values),
                "verdict": "无区分度" if len(error_flag_values) <= 1 else "取值范围见上",
            },
            "geoValue": {"distinctValues": dict(geo_value_values),
                         "verdict": "全空，无语义"},
            "timeValue": {"distinctValues": dict(list(time_value_values.items())[:3]),
                          "verdict": "恒为 Long.MIN，无语义"},
            "tId_mId": {"distinctValues": [list(k) for k in tid_mid_values][:3],
                        "verdict": "全空，无语义"},
            "valueSourceUsed": dict(value_source_used),
            "pValueDiffersFromErrorValue": sum(p["pValueDiffers"] for p in points),
            "pValueDiffersRatio": round(
                sum(p["pValueDiffers"] for p in points) / (rows - bad.total()), 6
            ) if rows - bad.total() else 0.0,
            "verdict": "以 errorValue 为准（pValue 为四舍五入显示值）",
        },
        "invalidValueMarkers": {
            "configured": list(options.invalid_values),
            "affectedPoints": dict(invalid_hits),
            "affectedRows": sum(invalid_hits.values()),
        },
        "badRows": {"byReason": dict(bad), "samples": bad_samples},
        "duplicateSamples": dup_samples,
        "points": points,
    }
    return report


# ---------------------------------------------------------------------------
# 控制台输出
# ---------------------------------------------------------------------------
def print_report(report: Dict[str, Any], top: int = 10) -> None:
    t = report["totals"]
    tr = report["timeRange"]
    print("\n" + "=" * 86)
    print("长城压铸时序 CSV 画像")
    print("=" * 86)
    print(f"源文件      : {report['_meta']['source_file']}")
    print(f"大小        : {report['_meta']['source_bytes']:,} bytes")
    if report["_meta"]["source_sha256"]:
        print(f"SHA-256     : {report['_meta']['source_sha256']}")
    print(f"总行数      : {t['rows']:,}   有效 {t['valid']:,}   坏行 {t['invalid']:,}")
    print(f"设备 / 点位 : {t['distinctDevices']} 台 / {t['distinctSeries']} 个序列")
    print(f"重复主键    : {t['duplicatePrimaryKeys']:,} 条 ({t['duplicateRatio']:.4%})")
    print(f"时间范围    : {tr['minLocal']} ~ {tr['maxLocal']}  (北京时间)")
    print(f"覆盖自然日  : {', '.join(tr['daysCovered'])}")
    print("-" * 86)
    print(f"{'设备ID':<16}{'设备名称':<18}{'行数':>9}{'点位数':>7}")
    for d in report["devices"]:
        print(f"{d['deviceId']:<16}{d['deviceName']:<18}{d['rows']:>9,}{d['points']:>7}")
    print("-" * 86)
    print(f"{'点位编码':<22}{'中文名':<22}{'条数':>8}{'distinct':>9}{'间隔p50':>9}{'间隔p95':>9}")
    for p in report["points"][:top]:
        p50 = f"{p['intervalP50Ms'] / 1000:.1f}s" if p["intervalP50Ms"] else "-"
        p95 = f"{p['intervalP95Ms'] / 1000:.1f}s" if p["intervalP95Ms"] else "-"
        print(f"{p['paramCode']:<22}{p['propertyName']:<22}{p['count']:>8,}"
              f"{p['distinct']:>9}{p50:>9}{p95:>9}")
    if len(report["points"]) > top:
        print(f"  ... 其余 {len(report['points']) - top} 个点位见 JSON 报告")
    print("-" * 86)
    ch = report["columnsHealth"]
    print("列体检      :")
    print(f"  numberValue 恒为哨兵 : {ch['numberValue']['alwaysFloat32MinSentinel']}")
    print(f"  errorFlag 取值       : {ch['errorFlag']['distinctValues']}")
    print(f"  errorValue≠pValue    : {ch['pValueDiffersFromErrorValue']:,} 行 "
          f"({ch['pValueDiffersRatio']:.2%})")
    iv = report["invalidValueMarkers"]
    print(f"  无效值标记 {iv['configured']} : {iv['affectedRows']:,} 行 / "
          f"{len(iv['affectedPoints'])} 个点位")
    if report["badRows"]["byReason"]:
        print(f"  坏行原因             : {report['badRows']['byReason']}")
    print("=" * 86 + "\n")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    p = Paths()
    parser = argparse.ArgumentParser(
        description="长城压铸时序 CSV 数据画像",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--input", default=str(p.default_csv), help="CSV 路径")
    parser.add_argument("--project-root", default=None,
                        help="工程根目录（默认取 mqtt_project 的父目录）")
    parser.add_argument("--out", default=None, help="报告输出路径（默认 tmp/profile_report.json）")
    parser.add_argument("--value-source", default="errorValue", choices=["errorValue", "pValue"],
                        help="取值来源（默认 errorValue 全精度）")
    parser.add_argument("--round-ms", type=int, default=0,
                        help="时间对齐粒度毫秒，0=原始（1000=向下对齐到秒）")
    parser.add_argument("--invalid-values", default="-1e7",
                        help="无效值标记，逗号分隔；传空串表示不设")
    parser.add_argument("--limit", type=int, default=None, help="只扫描前 N 行")
    parser.add_argument("--no-hash", action="store_true", help="跳过 SHA-256")
    parser.add_argument("--json-only", action="store_true", help="只写 JSON 不打印表格")
    parser.add_argument("--top", type=int, default=12, help="控制台展示前 N 个点位")
    parser.add_argument("--log-level", default="INFO")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    global LOG
    LOG = setup_logging(args.log_level)

    paths = Paths(args.project_root).ensure()
    csv_path = Path(args.input).expanduser().resolve()
    if not csv_path.exists():
        LOG.error("CSV 不存在：%s", csv_path)
        return 2

    invalid_values = tuple(
        float(x) for x in (args.invalid_values or "").split(",") if x.strip()
    ) or DEFAULT_INVALID_VALUES
    options = BuildOptions(
        value_source=args.value_source,
        round_ms=args.round_ms,
        invalid_values=invalid_values,
    )

    LOG.info("开始画像：%s", csv_path)
    report = profile(csv_path, options=options, do_hash=not args.no_hash, limit=args.limit)

    out = Path(args.out) if args.out else paths.profile_report
    save_json(out, report)
    LOG.info("报告已写入：%s", out)

    if not args.json_only:
        print_report(report, top=args.top)

    # 退出码：有坏行则返回 1，便于 CI/脚本判断
    return 1 if report["totals"]["invalid"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
