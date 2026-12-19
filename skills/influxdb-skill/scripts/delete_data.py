#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""删除数据脚本。

InfluxDB 2.x 通过 Delete API 按时间范围 + predicate 删除数据。
注意：无法按 field value 删除，predicate 只支持 measurement 与 tag。

用法示例：
    # 删除某 measurement 在指定时间范围内的全部数据
    python delete_data.py \
        --bucket shiyu \
        --measurement temperature \
        --start 2026-01-01T00:00:00Z \
        --stop 2026-12-31T00:00:00Z \
        --yes

    # 结合 tag 过滤删除
    python delete_data.py \
        --bucket shiyu \
        --measurement temperature \
        --predicate '_measurement="temperature" AND location="room1"' \
        --start 1970-01-01T00:00:00Z \
        --stop 2026-07-05T00:00:00Z \
        --yes
"""

import argparse
import sys

from influxdb_client.client.exceptions import InfluxDBError

from influx_client import get_client, INFLUXDB_ORG, INFLUXDB_BUCKET


def build_predicate(args) -> str:
    if args.predicate:
        return args.predicate
    parts = []
    if args.measurement:
        parts.append(f'_measurement="{args.measurement}"')
    if args.tags:
        for pair in args.tags.split(","):
            key, _, val = pair.partition("=")
            if key.strip():
                parts.append(f'{key.strip()}="{val.strip()}"')
    return " AND ".join(parts)


def main():
    parser = argparse.ArgumentParser(description="InfluxDB 2.x 数据删除")
    parser.add_argument("--bucket", default=INFLUXDB_BUCKET)
    parser.add_argument("--measurement", default="")
    parser.add_argument("--tags", default="", help="k1=v1,k2=v2 追加到 predicate")
    parser.add_argument("--predicate", default="", help="完整 predicate，优先级最高")
    parser.add_argument("--start", default="1970-01-01T00:00:00Z")
    parser.add_argument("--stop", default="2100-01-01T00:00:00Z")
    parser.add_argument("--yes", action="store_true", help="确认删除")
    args = parser.parse_args()

    predicate = build_predicate(args)
    if not predicate:
        print("❌ 需要指定 --measurement 或 --predicate")
        sys.exit(1)

    print("将执行删除：")
    print(f"  Bucket   : {args.bucket}")
    print(f"  时间范围 : {args.start} ~ {args.stop}")
    print(f"  Predicate: {predicate}")

    if not args.yes:
        print("⚠️ 删除不可恢复。请加 --yes 确认执行。")
        sys.exit(1)

    try:
        with get_client() as client:
            delete_api = client.delete_api()
            delete_api.delete(
                start=args.start,
                stop=args.stop,
                predicate=predicate,
                bucket=args.bucket,
                org=INFLUXDB_ORG,
            )
        print("✅ 删除完成")
    except InfluxDBError as exc:
        print(f"❌ 删除失败: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
