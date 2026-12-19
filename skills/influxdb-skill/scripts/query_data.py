#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""查询 / 读取数据脚本。支持原生 Flux、便捷过滤查询与聚合。

用法示例：
    # 1) 执行任意原生 Flux 查询
    python query_data.py flux --query 'from(bucket:"shiyu") |> range(start:-1h) |> limit(n:10)'

    # 从文件读取 Flux
    python query_data.py flux --file my_query.flux

    # 2) 便捷过滤查询
    python query_data.py filter \
        --bucket shiyu \
        --measurement temperature \
        --field value \
        --tags location=room1 \
        --start -1h \
        --limit 20

    # 3) 窗口聚合查询 (mean/sum/count/max/min/last/first)
    python query_data.py agg \
        --bucket shiyu \
        --measurement cpu \
        --field usage \
        --start -1d \
        --window 5m \
        --fn mean

    # 4) 结果导出为 CSV
    python query_data.py filter --bucket shiyu --measurement temperature \
        --field value --start -6h --csv data/out.csv
"""

import argparse
import sys

from influxdb_client.client.exceptions import InfluxDBError

from influx_client import get_client, INFLUXDB_ORG, INFLUXDB_BUCKET


def _parse_kv(text: str) -> dict:
    result = {}
    if not text:
        return result
    for pair in text.split(","):
        if not pair.strip():
            continue
        key, _, val = pair.partition("=")
        result[key.strip()] = val.strip()
    return result


def _build_filter_query(args) -> str:
    filters = [f'r._measurement == "{args.measurement}"']
    if args.field:
        filters.append(f'r._field == "{args.field}"')
    for k, v in _parse_kv(args.tags).items():
        filters.append(f'r.{k} == "{v}"')
    filter_expr = " and ".join(filters)
    query = (
        f'from(bucket: "{args.bucket}")\n'
        f"  |> range(start: {args.start}{_stop(args)})\n"
        f"  |> filter(fn: (r) => {filter_expr})"
    )
    if getattr(args, "window", None):
        query += (
            f"\n  |> aggregateWindow(every: {args.window}, "
            f"fn: {args.fn}, createEmpty: false)"
        )
    if args.limit:
        query += f"\n  |> limit(n: {args.limit})"
    return query


def _stop(args) -> str:
    return f", stop: {args.stop}" if getattr(args, "stop", None) else ""


def _run_and_output(client, query, csv_path=None):
    query_api = client.query_api()
    records = []
    for table in query_api.query(query, org=INFLUXDB_ORG):
        for rec in table.records:
            row = dict(rec.values)
            records.append(row)

    if csv_path:
        import csv as _csv

        if not records:
            print("ℹ️ 查询无结果，未生成文件")
            return
        # 收集所有列
        cols = []
        for r in records:
            for k in r.keys():
                if k not in cols:
                    cols.append(k)
        with open(csv_path, "w", newline="", encoding="utf-8") as fh:
            writer = _csv.DictWriter(fh, fieldnames=cols)
            writer.writeheader()
            writer.writerows(records)
        print(f"✅ 已导出 {len(records)} 条到 {csv_path}")
        return

    if not records:
        print("ℹ️ 查询无结果")
        return
    print(f"共 {len(records)} 条记录：")
    for r in records:
        t = r.get("_time")
        m = r.get("_measurement")
        f = r.get("_field")
        v = r.get("_value")
        print(f"  {t} | {m} | {f} = {v}")


def cmd_flux(client, args):
    if args.file:
        with open(args.file, encoding="utf-8") as fh:
            query = fh.read()
    else:
        query = args.query
    if not query:
        print("❌ 需要 --query 或 --file")
        sys.exit(1)
    _run_and_output(client, query, args.csv)


def cmd_filter(client, args):
    query = _build_filter_query(args)
    _run_and_output(client, query, args.csv)


def cmd_agg(client, args):
    query = _build_filter_query(args)
    _run_and_output(client, query, args.csv)


def build_parser():
    parser = argparse.ArgumentParser(description="InfluxDB 2.x 数据查询")
    sub = parser.add_subparsers(dest="mode", required=True)

    p_flux = sub.add_parser("flux", help="执行原生 Flux")
    p_flux.add_argument("--query")
    p_flux.add_argument("--file")
    p_flux.add_argument("--csv")

    p_filter = sub.add_parser("filter", help="便捷过滤查询")
    p_filter.add_argument("--bucket", default=INFLUXDB_BUCKET)
    p_filter.add_argument("--measurement", required=True)
    p_filter.add_argument("--field", default="")
    p_filter.add_argument("--tags", default="")
    p_filter.add_argument("--start", default="-1h")
    p_filter.add_argument("--stop")
    p_filter.add_argument("--limit", type=int, default=0)
    p_filter.add_argument("--csv")

    p_agg = sub.add_parser("agg", help="窗口聚合查询")
    p_agg.add_argument("--bucket", default=INFLUXDB_BUCKET)
    p_agg.add_argument("--measurement", required=True)
    p_agg.add_argument("--field", required=True)
    p_agg.add_argument("--tags", default="")
    p_agg.add_argument("--start", default="-1d")
    p_agg.add_argument("--stop")
    p_agg.add_argument("--window", default="5m")
    p_agg.add_argument(
        "--fn",
        default="mean",
        choices=["mean", "sum", "count", "max", "min", "last", "first", "median"],
    )
    p_agg.add_argument("--limit", type=int, default=0)
    p_agg.add_argument("--csv")

    return parser


DISPATCH = {"flux": cmd_flux, "filter": cmd_filter, "agg": cmd_agg}


def main():
    args = build_parser().parse_args()
    try:
        with get_client() as client:
            DISPATCH[args.mode](client, args)
    except InfluxDBError as exc:
        print(f"❌ 查询失败: {exc}")
        sys.exit(1)
    except FileNotFoundError as exc:
        print(f"❌ 文件不存在: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
