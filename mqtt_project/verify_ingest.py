#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""灌库结果校验 —— 用词典里的期望值反查 InfluxDB，证明「一条不少、一条不多、值没变」。

校验思路
--------
词典 ``dict/point_dictionary.json`` 是对**源 CSV 全量扫描**得出的，每个点位都记了
``stats.count``（该点位在 CSV 里的总行数，含无效值行）。于是可以构造一组恒等式：

    主表行数 + 拒绝表行数 == 词典 stats.count          （逐点位）

只要 78 个点位全部成立，就说明源文件的每一行都有了确定去向，没有静默丢弃。

在此基础上再做四类抽样：

1. **值抽样** —— 从 CSV 里按确定性步长取 N 个 (设备,点位,时刻)，回查主表，
   逐值比对 ``paramValue``。默认容差 0（float64 精确往返）。
2. **结构校验** —— 断言 tag 键集合**严格等于**模型里那 3 个 tag，field 齐全，
   且预留 measurement（equipment_status / equipment_alarm）里没有数据。
   InfluxDB 的 tag 不可 UPDATE，改过 tag 集合的 bucket 会永久残留旧 tag，
   只能在查询层发现 —— 这一项就是那道闸门。
3. **时间轴校验** —— 断言库内 ``_time`` 边界与 CSV ``collectTime`` **逐毫秒相等**，
   并显式排除「北京时间当 UTC 写」造成的 ±28,800,000 ms 整体偏移。
   若开启 ``writeTsUtc8``，额外校验 ``tsUtc8`` 文本往返。
4. **无效值抽样** —— 拿 3 个 ``-1e7`` 点位确认：拒绝表有记录、主表**没有**记录。

时区陷阱（务必注意）
--------------------
``_time`` 存的是 epoch 毫秒，也就是**真实 UTC 时间轴**，与 CSV ``collectTime``
一一对应、不做任何平移。``tsUtc8`` 是江淮约定的「北京时间文本但以 Z 结尾」字段，
它只是 ``_time + 8h`` 的冗余表示，默认**不写**（208k 行/天≈6 MB/天、2.2 GB/年）。
本脚本不再依赖 ``tsUtc8`` 存在：有则往返校验，无则只做毫秒边界比对。

用法::

    # 基本校验（对 counts + 值抽样 20 条）
    python3 verify_ingest.py

    # 加大抽样、只看摘要
    python3 verify_ingest.py --spot-check 100 --quiet

    # 生成 JSON 报告
    python3 verify_ingest.py --report-out ../tmp/verify_report.json

退出码：0=全通过；1=有校验项失败；2=配置/连接问题。
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sinks import resolve_env_overrides                           # noqa: E402
from ts_common import (                                          # noqa: E402
    BuildOptions, iter_events, load_json, now_utc8_text,
    save_json, setup_logging, ts_utc8_to_ms,
)
from tsdb_schema import (                                        # noqa: E402
    FIELD_KEYS, REJECT_TAG_KEYS, RESERVED_MEASUREMENTS, SERIES_IDENTITY, TAG_KEYS,
)

LOG = logging.getLogger("changcheng.verify")

# 抽样比对容差：float64 往返应精确相等，留一点余量防未来换成 float32
DEFAULT_TOLERANCE = 0.0


# ---------------------------------------------------------------------------
# 参数
# ---------------------------------------------------------------------------
def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="verify_ingest.py",
        description="用词典期望值反查 InfluxDB，校验灌库完整性",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    src = ap.add_argument_group("数据源与期望值")
    src.add_argument("--input", default=None, help="源 CSV（仅 --spot-check>0 时需要）")
    src.add_argument("--project-root", default=None, help="工程根目录")
    src.add_argument("--dict-dir", default=None, help="词典目录（默认 dict/）")
    src.add_argument("--point-dictionary", default=None,
                     help="点位词典路径（默认 <dict-dir>/point_dictionary.json）")

    tgt = ap.add_argument_group("落库目标")
    tgt.add_argument("--conf", default=None, help="落库配置（默认 conf/ts_sink.json）")
    tgt.add_argument("--bucket", default=None, help="覆盖 bucket")
    tgt.add_argument("--measurement", default=None, help="覆盖 measurement")
    tgt.add_argument("--reject-measurement", default=None, help="覆盖拒绝表名")

    chk = ap.add_argument_group("校验项")
    chk.add_argument("--spot-check", type=int, default=20,
                     help="值抽样条数（0=不抽样，只对 counts）")
    chk.add_argument("--spot-seed", type=int, default=20260801, help="抽样随机种子")
    chk.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE,
                     help="值比对相对容差（默认 0，精确相等）")
    chk.add_argument("--skip-counts", action="store_true", help="跳过逐点位行数校验")
    chk.add_argument("--skip-schema", action="store_true",
                     help="跳过结构校验（tag 必须严格等于模型 3 个 tag）")
    chk.add_argument("--skip-time", action="store_true",
                     help="跳过时间轴校验（_time 边界逐毫秒比对 + tsUtc8 往返）")
    chk.add_argument("--skip-invalid", action="store_true", help="跳过无效值路由校验")
    chk.add_argument("--min-pass-ratio", type=float, default=1.0,
                     help="行数校验最低通过率，1.0=必须全对")

    run = ap.add_argument_group("运行控制")
    run.add_argument("--report-out", default=None, help="JSON 报告输出路径")
    run.add_argument("--no-report", action="store_true", help="不写 JSON 报告")
    run.add_argument("--quiet", action="store_true", help="只打印摘要")
    run.add_argument("--json-only", action="store_true", help="只输出 JSON")
    run.add_argument("--verbose", action="store_true")
    run.add_argument("--log-level", default="INFO")
    return ap.parse_args(argv)


# ---------------------------------------------------------------------------
# Flux 查询
# ---------------------------------------------------------------------------
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def dt_to_ms(dt: datetime) -> int:
    """datetime → epoch 毫秒，**整数运算**。

    不能用 ``int(dt.timestamp() * 1000)``：``timestamp()`` 返回 float 秒，
    1785513601.001 这类值乘 1000 会得到 1785513601000.9997，
    ``int()`` 截断后少 1 ms，精确时刻比对就永远查不到。
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    delta = dt - _EPOCH
    return delta.days * 86_400_000 + delta.seconds * 1_000 + delta.microseconds // 1_000


def ms_to_rfc3339(ms: int) -> str:
    """epoch 毫秒 → Flux 可用的 RFC3339 UTC 字符串。

    不要用整数纳秒写 ``range(start:)``：在本机 InfluxDB 2.1.1 上
    ``range(start: 1785545105700000000, stop: ...)`` 会**返回 0 行**
    （实测），而同一窗口用 RFC3339 字符串能正常命中。
    """
    dt = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")


def _flux_counts(api, bucket: str, measurement: str, field: str) -> Dict[str, int]:
    """按 (deviceId, paramCode) 分组统计 field 行数。"""
    q = (
        f'from(bucket:"{bucket}")\n'
        f'  |> range(start: 0)\n'
        f'  |> filter(fn:(r)=> r._measurement=="{measurement}" and r._field=="{field}")\n'
        f'  |> group(columns:["deviceId","paramCode"])\n'
        f'  |> count()'
    )
    out: Dict[str, int] = {}
    for table in api.query(q):
        for rec in table.records:
            key = f"{rec['deviceId']}|{rec['paramCode']}"
            out[key] = int(rec.get_value())
    return out


def _flux_reject_reasons(api, bucket: str, reject_measurement: str,
                         field: str = "rawValue") -> Dict[str, Dict[str, int]]:
    q = (
        f'from(bucket:"{bucket}")\n'
        f'  |> range(start: 0)\n'
        f'  |> filter(fn:(r)=> r._measurement=="{reject_measurement}" and r._field=="{field}")\n'
        f'  |> group(columns:["deviceId","paramCode","reason"])\n'
        f'  |> count()'
    )
    out: Dict[str, Dict[str, int]] = {}
    for table in api.query(q):
        for rec in table.records:
            key = f"{rec['deviceId']}|{rec['paramCode']}"
            out.setdefault(key, {})[rec["reason"]] = int(rec.get_value())
    return out


def _flux_field_row_count(api, bucket: str, measurement: str, field: str) -> int:
    """统计某 field 的总行数，用于判断可选字段是否真的写入了。

    不能靠 ``schema.measurementFieldKeys`` 判断：tags/fields 的 schema 是
    「bucket 生命周期内出现过即存在」，一旦写过就永远报存在。
    """
    q = (
        f'from(bucket:"{bucket}")\n'
        f'  |> range(start: 0)\n'
        f'  |> filter(fn:(r)=> r._measurement=="{measurement}" and r._field=="{field}")\n'
        f'  |> count()'
    )
    total = 0
    for table in api.query(q):
        for rec in table.records:
            total += int(rec.get_value())
    return total


def _flux_record_at(api, bucket: str, measurement: str, series: Dict[str, str],
                    ts_ms: int) -> Optional[Dict[str, Any]]:
    """取某时刻整行（pivot 后的所有 field + tag）。"""
    start = ms_to_rfc3339(ts_ms - 1)
    stop = ms_to_rfc3339(ts_ms + 2)
    cond = " and ".join(f'r.{k}=="{v}"' for k, v in series.items())
    q = (
        f'from(bucket:"{bucket}")\n'
        f'  |> range(start: {start}, stop: {stop})\n'
        f'  |> filter(fn:(r)=> r._measurement=="{measurement}" and {cond})\n'
        f'  |> pivot(rowKey:["_time"], columnKey:["_field"], valueColumn:"_value")\n'
        f'  |> limit(n: 5)'
    )
    for table in api.query(q):
        for rec in table.records:
            t = rec.get_time()
            if t is not None and dt_to_ms(t) == ts_ms:
                return dict(rec.values)
    return None


def _flux_time_bounds(api, bucket: str, measurement: str) -> Tuple[Optional[int], Optional[int]]:
    """全表最早 / 最晚时刻。

    必须 ``keep(columns:["_time"]) |> group()`` 后再 min/max，否则
    ``min()`` 比的是 ``_value``（最小值所在的行），拿到的 ``_time`` 没有意义。
    """
    first = None
    last = None
    for agg, box in (("min", "first"), ("max", "last")):
        # min()/max() 只认 _value 列，所以把 _time 复制一份到 _value 再聚合，
        # 这样比较的就是时间本身，而不是「值最大/最小的那一行」的 _time。
        q = (
            f'from(bucket:"{bucket}")\n'
            f'  |> range(start: 0)\n'
            f'  |> filter(fn:(r)=> r._measurement=="{measurement}")\n'
            f'  |> keep(columns:["_time"])\n'
            f'  |> duplicate(column:"_time", as:"_value")\n'
            f'  |> group()\n'
            f'  |> {agg}()'
        )
        value = None
        for table in api.query(q):
            for rec in table.records:
                raw = rec.get_value()
                # duplicate 保留了时间类型，客户端会还原成 datetime
                value = dt_to_ms(raw) if isinstance(raw, datetime) else int(raw) // 1_000_000
        if box == "first":
            first = value
        else:
            last = value
    return first, last


# ---------------------------------------------------------------------------
# 校验项
# ---------------------------------------------------------------------------
def check_counts(*, api, bucket: str, measurement: str, reject_measurement: str,
                 points: Dict[str, Dict[str, Any]], quiet: bool
                 ) -> Dict[str, Any]:
    """逐点位核对 主表 + 拒绝表 == 词典期望行数。"""
    LOG.info("① 行数校验：主表 paramValue + 拒绝表 rawValue vs 词典 stats.count")
    main = _flux_counts(api, bucket, measurement, "paramValue")
    reject = _flux_counts(api, bucket, reject_measurement, "rawValue")

    expected_total = 0
    main_total = 0
    reject_total = 0
    fails: List[Dict[str, Any]] = []
    missing: List[str] = []

    for key, entry in sorted(points.items()):
        exp = int(entry.get("stats", {}).get("count") or 0)
        got_main = main.get(key, 0)
        got_rej = reject.get(key, 0)
        expected_total += exp
        main_total += got_main
        reject_total += got_rej
        if key not in main and key not in reject:
            missing.append(key)
        if got_main + got_rej != exp:
            fails.append({
                "series": key,
                "propertyName": entry.get("propertyName"),
                "expected": exp,
                "main": got_main,
                "reject": got_rej,
                "delta": got_main + got_rej - exp,
            })

    passed = len(points) - len(fails) - len(missing)
    ratio = passed / len(points) if points else 1.0
    ok = ratio >= 0  # 实际判定用下面

    if not quiet:
        LOG.info("   点位总数 %d | 通过 %d | 行数不符 %d | 完全缺失 %d",
                 len(points), passed, len(fails), len(missing))
        LOG.info("   期望总行数 %s = 主表 %s + 拒绝表 %s（实际合计 %s）",
                 f"{expected_total:,}", f"{main_total:,}", f"{reject_total:,}",
                 f"{main_total + reject_total:,}")
        for f in fails[:10]:
            LOG.warning("   ✗ %s（%s）期望 %d，主表 %d + 拒绝 %d，差 %+d",
                        f["series"], f["propertyName"], f["expected"],
                        f["main"], f["reject"], f["delta"])
        if len(fails) > 10:
            LOG.warning("   … 另有 %d 个点位不符（详见 JSON 报告）", len(fails) - 10)
        for m in missing[:10]:
            LOG.warning("   ✗ 序列完全缺失：%s", m)

    return {
        "name": "counts",
        "ok": len(fails) == 0 and len(missing) == 0
              and (main_total + reject_total) == expected_total,
        "pointCount": len(points),
        "passed": passed,
        "failed": len(fails),
        "missing": len(missing),
        "expectedTotalRows": expected_total,
        "mainRows": main_total,
        "rejectRows": reject_total,
        "actualTotalRows": main_total + reject_total,
        "failures": fails[:50],
        "missingSeries": missing[:50],
    }


def check_time(*, api, bucket: str, measurement: str,
               points: Dict[str, Dict[str, Any]], quiet: bool) -> Dict[str, Any]:
    """校验时间轴：``_time`` 毫秒边界必须与 CSV 完全一致。

    ``_time`` 存 epoch 毫秒 = 真实 UTC 时间轴，和 CSV ``collectTime`` 一一对应。
    这里做两件事：

    1. **边界逐毫秒相等** —— 库内最早/最晚时刻 == CSV 最早/最晚 collectTime。
    2. **排除整时区偏移** —— 显式断言差值不是 ±28,800,000 ms。这是实际踩过的坑：
       把北京时间当 UTC 写，边界会恰好差 8 小时，而「只比大致范围」的校验会放过它。

    ``tsUtc8`` 是可选冗余字段（默认不写）。若存在，额外做一次文本→毫秒往返校验。
    """
    LOG.info("② 时间轴校验：_time 必须与 CSV collectTime 逐毫秒相等（不允许 ±8h 平移）")
    first, last = _flux_time_bounds(api, bucket, measurement)
    exp_first = min((int(e["stats"]["firstTsMs"]) for e in points.values()
                     if e.get("stats", {}).get("firstTsMs")), default=None)
    exp_last = max((int(e["stats"]["lastTsMs"]) for e in points.values()
                    if e.get("stats", {}).get("lastTsMs")), default=None)

    range_ok = (first == exp_first and last == exp_last)

    shift_ms = 28_800_000          # 8 小时，北京时间 vs UTC 的典型错位量
    shift_hits: List[Dict[str, Any]] = []
    if exp_first is not None and first is not None and first != exp_first:
        shift_hits.append({"edge": "first", "expected": exp_first, "actual": first,
                           "deltaMs": first - exp_first,
                           "isTzShift": abs(first - exp_first) == shift_ms})
    if exp_last is not None and last is not None and last != exp_last:
        shift_hits.append({"edge": "last", "expected": exp_last, "actual": last,
                           "deltaMs": last - exp_last,
                           "isTzShift": abs(last - exp_last) == shift_ms})
    tz_shift_detected = any(h["isTzShift"] for h in shift_hits)

    # tsUtc8 可选：先看库里到底有没有
    ts_utc8_rows = _flux_field_row_count(api, bucket, measurement, "tsUtc8")
    ts_utc8_written = ts_utc8_rows > 0

    sample_keys = sorted(points.keys())[:3]
    samples: List[Dict[str, Any]] = []
    tz_ok = True
    if ts_utc8_written:
        for key in sample_keys:
            device_id, param_code = key.split("|", 1)
            ts_ms = int(points[key]["stats"]["firstTsMs"])
            rec = _flux_record_at(api, bucket, measurement,
                                  {"deviceId": device_id, "paramCode": param_code}, ts_ms)
            if rec is None:
                samples.append({"series": key, "found": False})
                tz_ok = False
                continue
            text = str(rec.get("tsUtc8") or "")
            back = ts_utc8_to_ms(text)
            delta = None if back is None else back - ts_ms
            ok = delta == 0
            tz_ok = tz_ok and ok
            samples.append({"series": key, "tsMs": ts_ms, "tsUtc8": text,
                            "roundTripMs": back, "deltaMs": delta, "ok": ok})
            if not quiet:
                LOG.info("   %s  _time=%s  tsUtc8=%s  往返差=%s ms  %s",
                         key, ts_ms, text, delta, "✓" if ok else "✗")
    elif not quiet:
        LOG.info("   未写入 tsUtc8 字段（writeTsUtc8=false），跳过文本往返校验")

    if not quiet:
        LOG.info("   时间范围：CSV %s ~ %s | 库内 %s ~ %s  %s",
                 exp_first, exp_last, first, last, "✓" if range_ok else "✗")
        for h in shift_hits:
            LOG.warning("   ✗ %s 边界偏移 %+d ms%s", h["edge"], h["deltaMs"],
                        " —— 疑似把北京时间当 UTC 写入（整体 +8h）"
                        if h["isTzShift"] else "")
    if tz_shift_detected:
        LOG.error("   ✗ 检测到整 8 小时平移：_time 应为真实 UTC，不得做时区换算后再写入")

    return {
        "name": "time",
        "ok": range_ok and tz_ok and not tz_shift_detected,
        "expectedFirstMs": exp_first,
        "expectedLastMs": exp_last,
        "actualFirstMs": first,
        "actualLastMs": last,
        "boundsMatch": range_ok,
        "tzShiftDetected": tz_shift_detected,
        "boundsMismatches": shift_hits,
        "tsUtc8Written": ts_utc8_written,
        "tsUtc8Rows": ts_utc8_rows,
        "timezoneNote": ("_time = CSV collectTime（真实 UTC 毫秒），不做任何平移；"
                         "tsUtc8 若写入则其文本语义为北京时间（+8h）"
                         if ts_utc8_written else
                         "_time = CSV collectTime（真实 UTC 毫秒），不做任何平移；"
                         "tsUtc8 未写入（可选冗余字段）"),
        "tsUtc8Samples": samples,
    }


def check_invalid(*, api, bucket: str, measurement: str, reject_measurement: str,
                  points: Dict[str, Dict[str, Any]], quiet: bool) -> Dict[str, Any]:
    """校验 -1e7 无效值点位：拒绝表有、主表无。"""
    LOG.info("③ 无效值路由校验：all_invalid 点位必须只出现在拒绝表")
    targets = [(k, v) for k, v in points.items()
               if v.get("dataQuality") == "all_invalid"]
    details: List[Dict[str, Any]] = []
    ok_all = True
    for key, entry in sorted(targets):
        device_id, param_code = key.split("|", 1)
        exp = int(entry["stats"]["count"])
        main_rows = 0
        q = (f'from(bucket:"{bucket}") |> range(start: 0)\n'
             f'  |> filter(fn:(r)=> r._measurement=="{measurement}" and r._field=="paramValue"'
             f' and r.deviceId=="{device_id}" and r.paramCode=="{param_code}")\n'
             f'  |> count()')
        for table in api.query(q):
            for rec in table.records:
                main_rows += int(rec.get_value())
        reasons = _flux_reject_reasons(api, bucket, reject_measurement)
        rej = reasons.get(key, {})
        rej_rows = sum(rej.values())
        ok = main_rows == 0 and rej_rows == exp
        ok_all = ok_all and ok
        details.append({"series": key, "expectedInvalid": exp,
                        "mainRows": main_rows, "rejectRows": rej_rows,
                        "reasons": rej, "ok": ok})
        if not quiet:
            LOG.info("   %s（%s）期望无效 %d → 主表 %d / 拒绝表 %d %s",
                     key, entry.get("propertyName"), exp, main_rows, rej_rows,
                     "✓" if ok else "✗")
    if not targets and not quiet:
        LOG.info("   （词典中没有 all_invalid 点位，跳过）")
    return {"name": "invalid", "ok": ok_all, "targets": len(targets), "details": details}


def check_spot(*, api, bucket: str, measurement: str, csv_path: Path,
               options: BuildOptions, spot_check: int, seed: int,
               tolerance: float, quiet: bool) -> Dict[str, Any]:
    """从 CSV 确定性抽样，回查主表逐值比对。"""
    LOG.info("④ 值抽样校验：%d 条", spot_check)
    if spot_check <= 0:
        return {"name": "spot", "ok": True, "skipped": True, "checked": 0}

    # 先收齐全部事件的时间戳（CSV 按 (设备,点位) 分块、非时间有序，必须整体抽样）
    samples: List[Dict[str, Any]] = []
    total = 0
    for _line_no, event in iter_events(csv_path, options=options):
        total += 1
        samples.append({
            "device_id": event.device_id,
            "param_code": event.param_code,
            "ts_ms": event.ts_ms,
            "value": event.value,
            "quality": event.quality,
            "property_name": event.property_name,
        })
    rng = random.Random(seed)
    good_pool = [s for s in samples if s["quality"] == "good"]
    pick = rng.sample(good_pool, min(spot_check, len(good_pool))) if good_pool else []

    checked = 0
    mismatches: List[Dict[str, Any]] = []
    for s in pick:
        rec = _flux_record_at(api, bucket, measurement,
                              {"deviceId": s["device_id"], "paramCode": s["param_code"]},
                              s["ts_ms"])
        checked += 1
        if rec is None:
            mismatches.append({"series": f"{s['device_id']}|{s['param_code']}",
                               "tsMs": s["ts_ms"], "error": "not_found_in_influxdb"})
            continue
        got = rec.get("paramValue")
        exp = s["value"]
        if got is None:
            mismatches.append({"series": f"{s['device_id']}|{s['param_code']}",
                               "tsMs": s["ts_ms"], "error": "missing_field_paramValue"})
            continue
        got_f = float(got)
        exp_f = float(exp)
        if tolerance <= 0:
            same = got_f == exp_f
        else:
            same = abs(got_f - exp_f) <= tolerance * max(1.0, abs(exp_f))
        if not same:
            mismatches.append({
                "series": f"{s['device_id']}|{s['param_code']}",
                "tsMs": s["ts_ms"], "expected": exp_f, "actual": got_f,
                "delta": got_f - exp_f,
            })
        elif not quiet:
            LOG.info("   ✓ %s|%s  %s  paramValue=%r", s["device_id"], s["param_code"],
                     s["ts_ms"], got_f)

    if not quiet:
        LOG.info("   CSV 事件总数 %s，抽样 %d 条，不符 %d 条",
                 f"{total:,}", checked, len(mismatches))
        for m in mismatches[:10]:
            LOG.warning("   ✗ %s", m)
    return {
        "name": "spot",
        "ok": not mismatches,
        "csvEvents": total,
        "requested": spot_check,
        "checked": checked,
        "mismatches": mismatches[:50],
        "mismatchCount": len(mismatches),
        "seed": seed,
        "tolerance": tolerance,
    }


def _flux_column_keys(api, bucket: str, measurement: str) -> List[str]:
    """读该 measurement 里**实际出现过**的全部列名（tag 与基础列混在一起）。

    为什么不用 ``schema.measurementTagKeys``：InfluxDB **2.1.1 OSS 实测它
    只返回 ``_start`` / ``_stop`` 两个值**，既不含 tag 也不含 field，是个
    不可用的实现（``measurementFieldKeys`` 更极端，直接返回 0 行）。
    ``keys()`` 是扫数据得出的，结果可信：返回
    ``_start/_stop/_time/_field/_measurement/_value`` 这些下划线基础列，
    外加真正的 tag 键。
    """
    q = (
        f'from(bucket:"{bucket}")\n'
        f'  |> range(start: 0)\n'
        f'  |> filter(fn:(r)=> r._measurement=="{measurement}")\n'
        f'  |> keys()\n'
        f'  |> keep(columns:["_value"])\n'
    )
    keys = set()
    for table in api.query(q):
        for rec in table.records:
            keys.add(str(rec.get_value()))
    return sorted(keys)


def _flux_tag_keys(api, bucket: str, measurement: str) -> List[str]:
    """tag 键 = 出现的列里，非 ``_`` 开头、且不是 Flux 生成的辅助列。"""
    return [k for k in _flux_column_keys(api, bucket, measurement)
            if not k.startswith("_") and k not in ("result", "table")]


def _flux_field_keys(api, bucket: str, measurement: str) -> List[str]:
    """field 键：用 ``_field`` 列的真实取值集合。

    不用 ``schema.measurementFieldKeys``（2.1.1 返回空），这里直接查
    ``_field`` 的 distinct 值。
    """
    q = (
        f'from(bucket:"{bucket}")\n'
        f'  |> range(start: 0)\n'
        f'  |> filter(fn:(r)=> r._measurement=="{measurement}")\n'
        f'  |> keep(columns:["_field"])\n'
        f'  |> distinct(column: "_field")\n'
    )
    keys = set()
    for table in api.query(q):
        for rec in table.records:
            keys.add(str(rec.get_value()))
    return sorted(keys)


def _flux_measurement_row_count(api, bucket: str, measurement: str) -> int:
    q = (
        f'from(bucket:"{bucket}")\n'
        f'  |> range(start: 0)\n'
        f'  |> filter(fn:(r)=> r._measurement=="{measurement}")\n'
        f'  |> count()'
    )
    total = 0
    for table in api.query(q):
        for rec in table.records:
            total += int(rec.get_value())
    return total


def check_schema(*, api, bucket: str, measurement: str, reject_measurement: str,
                 quiet: bool = False) -> Dict[str, Any]:
    """⑤ 结构校验：tag 集合必须与模型**完全一致**，field 必须齐全。

    为什么单列一项检查：InfluxDB 的 tag 一旦写入就不可 UPDATE。改过 tag 集合的
    bucket 里，旧序列会带着旧 tag 一直存在，``from()`` 把它们当普通列返回，
    于是「多出来的 tag」会静默污染下游（比如降采样任务把 deviceName/workshop
    一起带进分钟表，序列基数翻倍）。此检查是唯一能在查询层发现历史残留的手段，
    修法只有 ``ingest_csv_to_tsdb.py --recreate-bucket`` 重建重导。
    """
    if not quiet:
        LOG.info("⑤ 结构校验：tag 必须严格等于 %s", "/".join(TAG_KEYS))

    tag_keys = _flux_tag_keys(api, bucket, measurement)
    field_keys = _flux_field_keys(api, bucket, measurement)
    unexpected_tags = [t for t in tag_keys if t not in TAG_KEYS]
    missing_tags = [t for t in TAG_KEYS if t not in tag_keys]
    missing_fields = [f for f in FIELD_KEYS if f not in field_keys]

    ts_utc8_rows = _flux_field_row_count(api, bucket, measurement, "tsUtc8")

    # 预留 measurement：声明为 RESERVED_MEASUREMENTS 的必须为空，
    # 否则说明有别的写入方在往同一 measurement 写，模型说法就不成立了
    reserved_with_data = {}
    for name in RESERVED_MEASUREMENTS:
        rows = _flux_measurement_row_count(api, bucket, name)
        if rows:
            reserved_with_data[name] = rows

    reject_tag_keys = _flux_tag_keys(api, bucket, reject_measurement) \
        if _flux_measurement_row_count(api, bucket, reject_measurement) else []
    reject_unexpected = [t for t in reject_tag_keys if t not in REJECT_TAG_KEYS]

    ok = (not unexpected_tags and not missing_tags and not missing_fields
          and not reserved_with_data and not reject_unexpected)

    if not quiet:
        LOG.info("   tag 键      : %s", ", ".join(tag_keys) or "(空)")
        LOG.info("   field 键    : %s", ", ".join(field_keys) or "(空)")
        LOG.info("   tsUtc8 行数 : %s（%s）", f"{ts_utc8_rows:,}",
                 "已写入" if ts_utc8_rows else "未写入（writeTsUtc8=false）")
        if reserved_with_data:
            LOG.warning("   预留 measurement 已有数据：%s", reserved_with_data)
        if unexpected_tags:
            LOG.error("   ✗ 存在非预期 tag（改名前的旧序列残留）：%s", ", ".join(unexpected_tags))
            LOG.error("     修复：ingest_csv_to_tsdb.py --recreate-bucket 重建 bucket 后重导")
        if missing_tags:
            LOG.error("   ✗ 缺少 tag：%s", ", ".join(missing_tags))
        if missing_fields:
            LOG.error("   ✗ 缺少 field：%s", ", ".join(missing_fields))
        if reject_unexpected:
            LOG.error("   ✗ 拒绝表存在非预期 tag：%s", ", ".join(reject_unexpected))
        if ok:
            LOG.info("   ✓ 结构一致")

    return {
        "name": "schema",
        "ok": ok,
        "expectedTagKeys": list(TAG_KEYS),
        "tagKeys": tag_keys,
        "unexpectedTags": unexpected_tags,
        "missingTags": missing_tags,
        "fieldKeys": field_keys,
        "missingFields": missing_fields,
        "tsUtc8Rows": ts_utc8_rows,
        "reservedWithData": reserved_with_data,
        "rejectTagKeys": reject_tag_keys,
        "rejectUnexpectedTags": reject_unexpected,
    }


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    global LOG
    LOG = setup_logging("DEBUG" if args.verbose else args.log_level)

    # 路径
    from paths import Paths
    paths = Paths(args.project_root).ensure()

    sink_conf = load_json(Path(args.conf or paths.sink_conf), default=None)
    if sink_conf is None:
        LOG.error("落库配置不存在：%s", args.conf or paths.sink_conf)
        return 2
    sink_conf = resolve_env_overrides(sink_conf)
    influx = sink_conf.get("influxdb") or {}

    url = influx.get("url", "http://localhost:8086")
    token = influx.get("token", "")
    org = influx.get("org", "")
    bucket = args.bucket or influx.get("bucket", "changcheng_line_ts")
    measurement = args.measurement or influx.get("measurement", "equipment_ts")
    reject_measurement = (args.reject_measurement
                          or influx.get("rejectMeasurement", "equipment_ts_reject"))

    if not token:
        LOG.error("InfluxDB token 为空：请设置 CC_INFLUXDB_TOKEN 环境变量")
        return 2

    dict_dir = Path(args.dict_dir).expanduser().resolve() if args.dict_dir else paths.dict
    pd_path = Path(args.point_dictionary) if args.point_dictionary \
        else dict_dir / "point_dictionary.json"
    point_dict = load_json(pd_path, default=None)
    if point_dict is None:
        LOG.error("点位词典不存在：%s（先运行 build_dictionary.py）", pd_path)
        return 2
    points: Dict[str, Dict[str, Any]] = point_dict.get("points") or {}
    if not points:
        LOG.error("点位词典为空：%s", pd_path)
        return 2

    csv_path = Path(args.input).expanduser().resolve() if args.input else paths.default_csv
    if args.spot_check > 0 and not csv_path.exists():
        LOG.error("CSV 不存在，无法抽样：%s（用 --spot-check 0 跳过）", csv_path)
        return 2

    options = BuildOptions()

    LOG.info("=" * 70)
    LOG.info("校验目标 : %s  bucket=%s  measurement=%s", url, bucket, measurement)
    LOG.info("期望来源 : %s（%d 个点位）", pd_path, len(points))
    LOG.info("序列标识 : %s", "/".join(SERIES_IDENTITY))
    LOG.info("=" * 70)

    started = time.perf_counter()
    try:
        from influxdb_client import InfluxDBClient
    except ImportError:
        LOG.error("缺少依赖：pip install 'influxdb-client>=1.40,<2'")
        return 2

    checks: List[Dict[str, Any]] = []
    with InfluxDBClient(url=url, token=token, org=org, timeout=120_000) as client:
        api = client.query_api()
        if not args.skip_counts:
            checks.append(check_counts(
                api=api, bucket=bucket, measurement=measurement,
                reject_measurement=reject_measurement, points=points, quiet=args.quiet))
        if not args.skip_schema:
            checks.append(check_schema(
                api=api, bucket=bucket, measurement=measurement,
                reject_measurement=reject_measurement, quiet=args.quiet))
        if not args.skip_time:
            checks.append(check_time(api=api, bucket=bucket, measurement=measurement,
                                     points=points, quiet=args.quiet))
        if not args.skip_invalid:
            checks.append(check_invalid(
                api=api, bucket=bucket, measurement=measurement,
                reject_measurement=reject_measurement, points=points, quiet=args.quiet))
        if args.spot_check > 0:
            checks.append(check_spot(
                api=api, bucket=bucket, measurement=measurement, csv_path=csv_path,
                options=options, spot_check=args.spot_check, seed=args.spot_seed,
                tolerance=args.tolerance, quiet=args.quiet))

    elapsed = time.perf_counter() - started
    ok = all(c.get("ok") for c in checks)

    report = {
        "_meta": {
            "generatedAt": now_utc8_text(),
            "tool": "verify_ingest.py",
            "url": url,
            "org": org,
            "bucket": bucket,
            "measurement": measurement,
            "rejectMeasurement": reject_measurement,
            "pointDictionary": str(pd_path),
            "elapsedSeconds": round(elapsed, 3),
        },
        "ok": ok,
        "checks": checks,
    }

    if not args.no_report:
        out = Path(args.report_out) if args.report_out else paths.tmp / "verify_report.json"
        save_json(out, report)
        if not args.json_only:
            LOG.info("报告已写入：%s", out)

    if args.json_only:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if ok else 1

    print()
    print("=" * 70)
    print("校验结果")
    print("=" * 70)
    marks = {"counts": "① 行数  ", "schema": "⑤ 结构  ", "time": "② 时区  ",
             "invalid": "③ 无效值", "spot": "④ 值抽样"}
    for c in checks:
        label = marks.get(c["name"], c["name"])
        print(f"  {label}  : {'通过 ✓' if c.get('ok') else '失败 ✗'}")
        if c["name"] == "counts":
            print(f"             期望 {c['expectedTotalRows']:,} 行"
                  f" = 主表 {c['mainRows']:,} + 拒绝表 {c['rejectRows']:,}"
                  f"（实得 {c['actualTotalRows']:,}）")
            if c.get("failed"):
                print(f"             行数不符点位 {c['failed']} 个，"
                      f"完全缺失 {c['missing']} 个")
        elif c["name"] == "schema":
            print(f"             tag 键 {'/'.join(c['tagKeys']) or '(空)'}"
                  f" | field {len(c['fieldKeys'])} 个"
                  f" | tsUtc8 {c['tsUtc8Rows']:,} 行")
            if c.get("unexpectedTags"):
                print(f"             ⚠️ 非预期 tag：{', '.join(c['unexpectedTags'])}"
                      f"（用 --recreate-bucket 重导）")
            if c.get("reservedWithData"):
                print(f"             ⚠️ 预留 measurement 已有数据：{c['reservedWithData']}")
        elif c["name"] == "spot":
            if c.get("skipped"):
                print("             已跳过")
            else:
                print(f"             抽样 {c['checked']} 条，不符 {c['mismatchCount']} 条")
        elif c["name"] == "invalid":
            print(f"             覆盖 {c['targets']} 个全无效点位")
        elif c["name"] == "time":
            print(f"             CSV 时间范围 {c['expectedFirstMs']} ~ {c['expectedLastMs']}")
    print("-" * 70)
    print(f"  总判定  : {'全部通过 ✓✓✓' if ok else '存在失败项 ✗'}")
    print(f"  耗时    : {elapsed:.2f} 秒")
    print("=" * 70)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
