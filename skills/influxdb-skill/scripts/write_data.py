#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""写入 / 插入数据脚本。支持多种输入方式。

用法示例：
    # 1) 命令行直接写入单条 (measurement + tags + fields)
    python write_data.py point \
        --bucket shiyu \
        --measurement temperature \
        --tags location=room1,sensor=T001 \
        --fields value=23.5,battery=98

    # 2) Line Protocol 字符串（可多行，用分号或换行分隔）
    python write_data.py line \
        --bucket shiyu \
        --data 'weather,location=us temperature=82;weather,location=cn temperature=30'

    # 3) 从 CSV 文件批量写入
    #    CSV 需含列: measurement,time(可选),tag_*,field_*
    #    例如: measurement,tag_host,field_cpu,field_mem,time
    python write_data.py csv --bucket shiyu --file data/sample.csv

    # 4) 从 JSON 文件批量写入（记录数组，见 data/ 样例格式）
    python write_data.py json --bucket shiyu --file data/sample.json
"""

import argparse
import csv
import json
import sys
import time

from influxdb_client import Point, WritePrecision
from influxdb_client.client.write_api import SYNCHRONOUS
from influxdb_client.client.exceptions import InfluxDBError

from influx_client import get_client, INFLUXDB_ORG, INFLUXDB_BUCKET


def _parse_kv(text: str) -> dict:
    """解析 'k1=v1,k2=v2' 形式的字符串为 dict。"""
    result = {}
    if not text:
        return result
    for pair in text.split(","):
        if not pair.strip():
            continue
        key, _, val = pair.partition("=")
        result[key.strip()] = val.strip()
    return result


def _coerce_number(val: str):
    """尽量把字符串转换为 int / float，失败则保留字符串。"""
    try:
        if "." in val or "e" in val.lower():
            return float(val)
        return int(val)
    except (ValueError, AttributeError):
        return val


def cmd_point(write_api, args):
    tags = _parse_kv(args.tags)
    fields = _parse_kv(args.fields)
    if not fields:
        print("❌ 至少需要一个 field")
        sys.exit(1)
    point = Point(args.measurement)
    for k, v in tags.items():
        point = point.tag(k, v)
    for k, v in fields.items():
        point = point.field(k, _coerce_number(v))
    point = point.time(time.time_ns(), WritePrecision.NS)
    write_api.write(bucket=args.bucket, org=INFLUXDB_ORG, record=point)
    print(f"✅ 写入 1 条到 {args.bucket}/{args.measurement}")


def cmd_line(write_api, args):
    raw = args.data.replace(";", "\n")
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    write_api.write(bucket=args.bucket, org=INFLUXDB_ORG, record="\n".join(lines))
    print(f"✅ 写入 {len(lines)} 条 Line Protocol 到 {args.bucket}")


def cmd_csv(write_api, args):
    points = []
    with open(args.file, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            measurement = row.get("measurement")
            if not measurement:
                continue
            point = Point(measurement)
            has_field = False
            for col, val in row.items():
                if col in ("measurement", "time") or val == "":
                    continue
                if col.startswith("tag_"):
                    point = point.tag(col[4:], val)
                elif col.startswith("field_"):
                    point = point.field(col[6:], _coerce_number(val))
                    has_field = True
            if row.get("time"):
                point = point.time(row["time"])
            if has_field:
                points.append(point)
    if not points:
        print("❌ CSV 中没有可写入的数据行")
        sys.exit(1)
    write_api.write(bucket=args.bucket, org=INFLUXDB_ORG, record=points)
    print(f"✅ 从 {args.file} 写入 {len(points)} 条到 {args.bucket}")


def cmd_json(write_api, args):
    with open(args.file, encoding="utf-8") as fh:
        records = json.load(fh)
    if isinstance(records, dict):
        records = [records]
    write_api.write(bucket=args.bucket, org=INFLUXDB_ORG, record=records)
    print(f"✅ 从 {args.file} 写入 {len(records)} 条到 {args.bucket}")


def build_parser():
    parser = argparse.ArgumentParser(description="InfluxDB 2.x 数据写入")
    sub = parser.add_subparsers(dest="mode", required=True)

    p_point = sub.add_parser("point", help="命令行单条写入")
    p_point.add_argument("--bucket", default=INFLUXDB_BUCKET)
    p_point.add_argument("--measurement", required=True)
    p_point.add_argument("--tags", default="", help="k1=v1,k2=v2")
    p_point.add_argument("--fields", required=True, help="k1=v1,k2=v2")

    p_line = sub.add_parser("line", help="Line Protocol 写入")
    p_line.add_argument("--bucket", default=INFLUXDB_BUCKET)
    p_line.add_argument("--data", required=True)

    p_csv = sub.add_parser("csv", help="从 CSV 文件写入")
    p_csv.add_argument("--bucket", default=INFLUXDB_BUCKET)
    p_csv.add_argument("--file", required=True)

    p_json = sub.add_parser("json", help="从 JSON 文件写入")
    p_json.add_argument("--bucket", default=INFLUXDB_BUCKET)
    p_json.add_argument("--file", required=True)

    return parser


DISPATCH = {
    "point": cmd_point,
    "line": cmd_line,
    "csv": cmd_csv,
    "json": cmd_json,
}


def main():
    args = build_parser().parse_args()
    try:
        with get_client() as client:
            write_api = client.write_api(write_options=SYNCHRONOUS)
            DISPATCH[args.mode](write_api, args)
    except InfluxDBError as exc:
        print(f"❌ 写入失败: {exc}")
        sys.exit(1)
    except FileNotFoundError as exc:
        print(f"❌ 文件不存在: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
