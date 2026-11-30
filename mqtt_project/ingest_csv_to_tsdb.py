#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长城压铸时序 —— CSV → 时序库 / MQTT 回放主程序。

一条命令同时支持四种落地方式（可任意组合）：

    --sink influx     直写 InfluxDB 2.x（默认）
    --sink mqtt       把 CSV 当作 MQTT 生产者回放，交给既有消费者
    --sink both       两条链路同时跑（用于并行验证与灰度对比）
    --sink dry-run    不连任何服务，只校验字段拼装并打印 line protocol 样例

典型用法::

    # 1) 先干跑 500 行，确认字段正确
    python3 mqtt_project/ingest_csv_to_tsdb.py --sink dry-run --limit 500

    # 2) 全量灌库（需 INFLUXDB_TOKEN）
    export INFLUXDB_TOKEN=xxx
    python3 mqtt_project/ingest_csv_to_tsdb.py

    # 3) 只灌压铸机、只灌指定时段
    python3 mqtt_project/ingest_csv_to_tsdb.py \
        --devices SP-YZ-JQ0443 --from 2026-08-01 --to 2026-08-01

    # 4) MQTT 回放（10 倍速）
    python3 mqtt_project/ingest_csv_to_tsdb.py --sink mqtt --speed 10

设计要点
--------
* **流式**：``iter_events`` 逐行产出，内存占用与文件大小无关。
* **幂等**：InfluxDB 对同一 series + 同一时间戳是覆盖语义，重复灌库不会产生重复点。
* **可审计**：坏行与被判无效的行分别进 ``equipment_ts_reject``，主序列始终干净。
* **可中断**：Ctrl-C 会先 flush 再打印已有统计，不会丢已确认写入的数据。
"""

from __future__ import annotations

import argparse
import signal
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from paths import Paths                                          # noqa: E402
from sinks import BaseSink, DryRunSink, InfluxSink, MqttSink     # noqa: E402
from sinks import resolve_env_overrides                          # noqa: E402
from ts_common import (                                          # noqa: E402
    DEFAULT_INVALID_VALUES, BadRow, BuildOptions, Counter,
    day_bounds_utc8, iter_events, load_json, now_utc8_text,
    parse_ts_utc8, save_json, setup_logging, verify_header,
)
from tsdb_schema import MEASUREMENT_MODEL                        # noqa: E402

LOG = setup_logging("INFO")

VALID_INVALID_POLICIES = ("reject", "skip", "keep")


# ---------------------------------------------------------------------------
# 参数
# ---------------------------------------------------------------------------
def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    p = Paths()
    ap = argparse.ArgumentParser(
        description="长城压铸时序数据 —— CSV → InfluxDB / MQTT",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    src = ap.add_argument_group("数据源")
    src.add_argument("--input", default=str(p.default_csv), help="源 CSV 路径")
    src.add_argument("--encoding", default=None,
                     help="源 CSV 编码；默认自动探测（UTF-8-BOM 优先，其次 GB18030）")
    src.add_argument("--project-root", default=None, help="工程根目录")
    src.add_argument("--from", dest="since", default=None,
                     help="起始时间（含）：2026-08-01 或 2026-08-01T12:00:00")
    src.add_argument("--to", dest="until", default=None,
                     help="结束时间（含）：2026-08-01 表示该日 23:59:59.999")
    src.add_argument("--devices", default=None, help="只处理这些设备，逗号分隔")
    src.add_argument("--points", default=None, help="只处理这些点位，逗号分隔")
    src.add_argument("--limit", type=int, default=None, help="最多处理 N 条事件")

    val = ap.add_argument_group("取值规则")
    val.add_argument("--value-source", default="errorValue",
                     choices=["errorValue", "pValue"],
                     help="取值列：errorValue=全精度真实值（默认）")
    val.add_argument("--round-ms", type=int, default=0,
                     help="时间对齐粒度（毫秒），0=不对齐")
    val.add_argument("--invalid-values", default="-1e7",
                     help="无效值哨兵，逗号分隔")
    val.add_argument("--invalid-policy", default="reject", choices=VALID_INVALID_POLICIES,
                     help="命中无效值时的处理：reject=写拒绝表(默认)/skip=丢弃/keep=照写主表")
    val.add_argument("--dedup", action="store_true",
                     help="按 (设备,点位,时间) 去重（源数据已测得 0 重复，默认关闭）")

    snk = ap.add_argument_group("落库目标")
    snk.add_argument("--sink", default="influx",
                     choices=["influx", "mqtt", "both", "dry-run"])
    snk.add_argument("--conf", default=str(p.sink_conf), help="落库配置文件")
    snk.add_argument("--dict-dir", default=str(p.dict),
                     help="词典目录（MQTT 回放时补 unit/lsl/usl）")
    snk.add_argument("--batch", type=int, default=None, help="批量写条数")
    snk.add_argument("--flush-interval-ms", type=int, default=None)
    snk.add_argument("--no-create-bucket", action="store_true",
                     help="不自动创建 bucket")
    snk.add_argument("--recreate-bucket", action="store_true",
                     help="⚠️ 先删除目标 bucket 再重建（会清空全部数据）。"
                          "仅在 tag 集合变更后使用：InfluxDB 的 tag 不可 UPDATE，"
                          "旧 tagset 的序列会与新序列并存")
    snk.add_argument("--no-reject-write", action="store_true",
                     help="不写拒绝 measurement，只计数")
    snk.add_argument("--speed", type=float, default=0.0,
                     help="MQTT 回放倍速：0=全速(默认)，1=原速，10=10 倍速")
    snk.add_argument("--show-lines", type=int, default=3,
                     help="dry-run 打印的 line protocol 样例条数")

    run = ap.add_argument_group("运行控制")
    run.add_argument("--stats-out", default=None,
                     help="统计结果输出路径（默认 tmp/ingest_stats.json）")
    run.add_argument("--progress-every", type=int, default=20_000)
    run.add_argument("--fail-fast", action="store_true", help="首次写入失败即退出")
    run.add_argument("--verbose", action="store_true")
    run.add_argument("--log-level", default="INFO")
    return ap.parse_args(argv)


def _parse_bound(text: Optional[str], *, is_end: bool) -> Optional[int]:
    """解析时间边界。纯日期时，start 取当日 00:00:00.000，end 取 23:59:59.999。"""
    if not text:
        return None
    text = text.strip()
    if len(text) == 10:
        start_ms, end_ms = day_bounds_utc8(text)
        return end_ms if is_end else start_ms
    dt = parse_ts_utc8(text)
    if dt is not None:
        return int(dt.timestamp() * 1000)
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return int(datetime.strptime(text, fmt).timestamp() * 1000) - 0
        except ValueError:
            continue
    raise SystemExit(f"无法解析时间边界：{text}")


def _split(text: Optional[str]) -> Optional[List[str]]:
    if not text:
        return None
    items = [x.strip() for x in text.split(",") if x.strip()]
    return items or None


# ---------------------------------------------------------------------------
# sink 装配
# ---------------------------------------------------------------------------
def build_sinks(args: argparse.Namespace, sink_conf: Dict[str, Any],
                dict_meta: Dict[str, Dict[str, Any]]) -> List[BaseSink]:
    influx = sink_conf.get("influxdb") or {}
    mqtt_conf = sink_conf.get("mqtt") or {}
    defaults = sink_conf.get("defaults") or {}
    measurement = influx.get("measurement", "equipment_ts")
    batch = args.batch or int(defaults.get("batchSize") or influx.get("batchSize") or 2000)
    flush_ms = args.flush_interval_ms or int(influx.get("flushIntervalMs") or 3000)

    sinks: List[BaseSink] = []
    write_ts_utc8 = bool(influx.get("writeTsUtc8", False))
    if args.sink == "dry-run":
        sinks.append(DryRunSink(measurement, show_lines=args.show_lines,
                                write_ts_utc8=write_ts_utc8))
        return sinks

    if args.sink in ("influx", "both"):
        sinks.append(InfluxSink(
            url=influx.get("url", "http://localhost:8086"),
            token=influx.get("token", ""),
            org=influx.get("org", "shiyu"),
            bucket=influx.get("bucket", "changcheng_line_ts"),
            retention_days=int(influx.get("retentionDays") or 365),
            measurement=measurement,
            reject_measurement=influx.get("rejectMeasurement", "equipment_ts_reject"),
            batch_size=batch,
            flush_interval_ms=flush_ms,
            create_bucket=not args.no_create_bucket,
            write_rejects=not args.no_reject_write,
            write_ts_utc8=write_ts_utc8,
            recreate_bucket=bool(args.recreate_bucket),
        ))

    if args.sink in ("mqtt", "both"):
        sinks.append(MqttSink(
            host=mqtt_conf.get("host", "localhost"),
            port=int(mqtt_conf.get("port") or 1883),
            username=mqtt_conf.get("username", ""),
            password=mqtt_conf.get("password", ""),
            client_id=mqtt_conf.get("clientId", "cc_line_ts_replay"),
            topic=mqtt_conf.get("topic", ""),
            qos=int(mqtt_conf.get("qos") or 1),
            keepalive=int(mqtt_conf.get("keepalive") or 60),
            offline_cache=int(mqtt_conf.get("offlineCache") or 5000),
            speed=args.speed,
            dict_meta=dict_meta,
            verbose=args.verbose,
        ))
    return sinks


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    global LOG
    LOG = setup_logging("DEBUG" if args.verbose else args.log_level)

    paths = Paths(args.project_root).ensure()
    csv_path = Path(args.input).expanduser().resolve()
    if not csv_path.exists():
        LOG.error("CSV 不存在：%s", csv_path)
        return 2
    verify_header(csv_path, encoding=args.encoding)

    sink_conf = load_json(Path(args.conf), default=None)
    if sink_conf is None:
        LOG.error("落库配置不存在：%s", args.conf)
        return 2
    # 环境变量覆盖（INFLUXDB_TOKEN 等凭据不落盘）
    sink_conf = resolve_env_overrides(sink_conf)

    # 词典（可选）—— 用于 MQTT 回放补齐 unit/lsl/usl 与设备维度
    dict_dir = Path(args.dict_dir).expanduser().resolve()
    point_dict = load_json(dict_dir / "point_dictionary.json", default=None) or {}
    device_dict = load_json(dict_dir / "device_dictionary.json", default=None) or {}
    dict_points: Dict[str, Dict[str, Any]] = point_dict.get("points") or {}
    dict_devices = {d["deviceId"]: d for d in (device_dict.get("devices") or [])}

    invalid_values = tuple(
        float(x) for x in (args.invalid_values or "").split(",") if x.strip()
    ) or DEFAULT_INVALID_VALUES
    options = BuildOptions(
        value_source=args.value_source,
        round_ms=args.round_ms,
        invalid_values=invalid_values,
    )

    sinks = build_sinks(args, sink_conf, dict_points)
    since_ms = _parse_bound(args.since, is_end=False)
    until_ms = _parse_bound(args.until, is_end=True)
    devices = _split(args.devices)
    points = _split(args.points)

    counters = Counter()
    by_device = Counter()
    by_reason = Counter()
    seen: set = set()
    started = time.perf_counter()
    started_at = now_utc8_text()

    LOG.info("=" * 70)
    LOG.info("源文件   : %s", csv_path)
    LOG.info("通道     : %s", args.sink)
    LOG.info("测量模型 : %s", MEASUREMENT_MODEL)
    LOG.info("取值列   : %s   无效值: %s   策略: %s",
             args.value_source, invalid_values, args.invalid_policy)
    LOG.info("时间窗   : %s ~ %s", args.since or "全量", args.until or "全量")
    if devices:
        LOG.info("设备过滤 : %s", devices)
    if points:
        LOG.info("点位过滤 : %s", points)
    LOG.info("=" * 70)

    def on_bad_row(line_no: int, row: Dict[str, str], exc: BadRow) -> None:
        counters.add("badRow")
        by_reason.add(exc.reason)
        for s in sinks:
            s.write_bad_row(line_no, row, exc.reason, exc.detail)
        if counters["badRow"] <= 5:
            LOG.warning("坏行 csvLine=%d reason=%s detail=%s", line_no, exc.reason, exc.detail)

    def _sigint(_signo, _frame):
        raise KeyboardInterrupt

    old_handler = None
    try:
        old_handler = signal.signal(signal.SIGINT, _sigint)
    except (ValueError, OSError):                          # 非主线程
        old_handler = None

    aborted = False
    try:
        for s in sinks:
            s.open()

        for line_no, event in iter_events(
            csv_path,
            options=options,
            devices=dict_devices or None,
            points=dict_points or None,
            limit=args.limit,
            since_ms=since_ms,
            until_ms=until_ms,
            device_filter=devices,
            point_filter=points,
            on_bad_row=on_bad_row,
            encoding=args.encoding,
        ):
            counters.add("read")

            if args.dedup:
                key = (event.device_id, event.param_code, event.ts_ms)
                if key in seen:
                    counters.add("duplicate")
                    continue
                seen.add(key)

            # 无效值策略
            if event.quality != "good":
                counters.add("invalidMarker")
                if args.invalid_policy == "skip":
                    counters.add("skipped")
                    continue
                if args.invalid_policy == "reject":
                    for s in sinks:
                        s.write_reject(event, event.quality,
                                       f"value={event.value} 命中无效值 {invalid_values}")
                    counters.add("skipped")
                    continue

            counters.add("valid")
            by_device.add(event.device_id)
            ok = True
            for s in sinks:
                try:
                    if not s.write(event):
                        ok = False
                except Exception as exc:                   # noqa: BLE001
                    s.failed += 1
                    ok = False
                    LOG.error("写入异常 csvLine=%d %s/%s：%s",
                              line_no, event.device_id, event.param_code, exc)
                    if args.fail_fast:
                        raise
            if ok:
                counters.add("written")
            else:
                counters.add("writeFailed")

            if args.progress_every and counters["read"] % args.progress_every == 0:
                elapsed = time.perf_counter() - started
                LOG.info("进度 %d 行 | 有效 %d | 写入 %d | %.0f 行/秒",
                         counters["read"], counters.get("valid", 0),
                         counters.get("written", 0),
                         counters["read"] / elapsed if elapsed > 0 else 0)

    except KeyboardInterrupt:
        aborted = True
        LOG.warning("收到中断信号，正在 flush 已缓冲数据……")
    except Exception as exc:                               # noqa: BLE001
        LOG.exception("灌库失败：%s", exc)
        aborted = True
    finally:
        for s in sinks:
            try:
                s.close()
            except Exception as exc:                       # noqa: BLE001
                LOG.error("关闭 %s 失败：%s", s.name, exc)
        if old_handler is not None:
            try:
                signal.signal(signal.SIGINT, old_handler)
            except (ValueError, OSError):
                pass

    elapsed = time.perf_counter() - started

    def c(key: str) -> int:
        """Counter 是 dict 子类，未命中的键会 KeyError，统一取 0。"""
        return int(counters.get(key, 0) or 0)

    stats = {
        "_meta": {
            "generated_by": "mqtt_project/ingest_csv_to_tsdb.py",
            "startedAt": started_at,
            "finishedAt": now_utc8_text(),
            "aborted": aborted,
            "sourceFile": str(csv_path),
            "sink": args.sink,
        },
        "counters": {
            "read": c("read"),
            "valid": c("valid"),
            "written": c("written"),
            "skipped": c("skipped"),
            "invalidMarker": c("invalidMarker"),
            "duplicate": c("duplicate"),
            "badRow": c("badRow"),
            "writeFailed": c("writeFailed"),
        },
        "byDevice": dict(by_device),
        "badRowReasons": dict(by_reason),
        "performance": {
            "elapsedSeconds": round(elapsed, 3),
            "rowsPerSecond": round(c("read") / elapsed, 1) if elapsed > 0 else None,
        },
        "sinks": [s.summary() for s in sinks],
        "config": {
            "encoding": args.encoding or "auto",
            "valueSource": args.value_source,
            "roundMs": args.round_ms,
            "invalidValues": list(invalid_values),
            "invalidPolicy": args.invalid_policy,
            "dedup": args.dedup,
            "since": args.since,
            "until": args.until,
            "devices": devices,
            "points": points,
            "limit": args.limit,
            "speed": args.speed,
        },
    }

    stats_out = Path(args.stats_out) if args.stats_out else (paths.tmp / "ingest_stats.json")
    save_json(stats_out, stats)

    print()
    print("=" * 70)
    print("灌库结果")
    print("=" * 70)
    print(f"  读取事件        : {c('read'):,}")
    print(f"  有效事件        : {c('valid'):,}")
    print(f"  成功写入        : {c('written'):,}")
    print(f"  跳过（无效值）  : {c('skipped'):,}"
          f"（其中命中 -1e7 等哨兵 {c('invalidMarker'):,}）")
    print(f"  结构坏行        : {c('badRow'):,}")
    print(f"  重复（已去重）  : {c('duplicate'):,}")
    print(f"  写入失败        : {c('writeFailed'):,}")
    print(f"  耗时            : {elapsed:.2f} 秒"
          f"（{stats['performance']['rowsPerSecond']} 行/秒）")
    for s in stats["sinks"]:
        print(f"  · {s['sink']:8s} written={s['written']:,} "
              f"rejected={s['rejected']:,} failed={s['failed']:,}")
    for dev, n in sorted(by_device.items(), key=lambda kv: -kv[1]):
        print(f"  · {dev:16s} {n:,} 条")
    print(f"\n  统计已写入：{stats_out}")
    print("=" * 70)

    if aborted:
        return 130
    if c("writeFailed") or c("badRow"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
