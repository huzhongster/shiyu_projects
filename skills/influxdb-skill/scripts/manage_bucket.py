#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Bucket 管理脚本：创建 / 列出 / 查看 / 更新 / 删除 Bucket。

用法示例：
    # 列出所有 bucket
    python manage_bucket.py list

    # 创建 bucket（保留 30 天，0 表示永久保留）
    python manage_bucket.py create --name iot_data --retention-days 30

    # 查看单个 bucket 详情
    python manage_bucket.py get --name iot_data

    # 更新 bucket 保留策略
    python manage_bucket.py update --name iot_data --retention-days 90

    # 删除 bucket（需 --yes 确认）
    python manage_bucket.py delete --name iot_data --yes
"""

import argparse
import sys

from influxdb_client import BucketRetentionRules
from influxdb_client.client.exceptions import InfluxDBError

from influx_client import get_client, get_org_id


def _fmt_retention(bucket) -> str:
    rules = bucket.retention_rules or []
    if not rules:
        return "永久"
    secs = rules[0].every_seconds
    if secs == 0:
        return "永久"
    return f"{secs // 86400} 天 ({secs}s)"


def cmd_list(client, args):
    buckets = client.buckets_api().find_buckets().buckets
    print(f"共 {len(buckets)} 个 Bucket:")
    print(f"{'名称':<30} {'ID':<20} 保留策略")
    print("-" * 70)
    for b in buckets:
        print(f"{b.name:<30} {b.id:<20} {_fmt_retention(b)}")


def cmd_get(client, args):
    bucket = client.buckets_api().find_bucket_by_name(args.name)
    if not bucket:
        print(f"❌ 未找到 Bucket: {args.name}")
        sys.exit(1)
    print(f"名称    : {bucket.name}")
    print(f"ID      : {bucket.id}")
    print(f"Org ID  : {bucket.org_id}")
    print(f"保留策略: {_fmt_retention(bucket)}")
    print(f"创建时间: {bucket.created_at}")


def cmd_create(client, args):
    buckets_api = client.buckets_api()
    existing = buckets_api.find_bucket_by_name(args.name)
    if existing:
        print(f"⚠️ Bucket '{args.name}' 已存在 (ID: {existing.id})，跳过创建")
        return
    org_id = get_org_id(client)
    rules = None
    if args.retention_days and args.retention_days > 0:
        rules = BucketRetentionRules(
            type="expire", every_seconds=args.retention_days * 86400
        )
    bucket = buckets_api.create_bucket(
        bucket_name=args.name, retention_rules=rules, org_id=org_id
    )
    print(f"✅ 创建成功: {bucket.name} (ID: {bucket.id}, 保留: {_fmt_retention(bucket)})")


def cmd_update(client, args):
    buckets_api = client.buckets_api()
    bucket = buckets_api.find_bucket_by_name(args.name)
    if not bucket:
        print(f"❌ 未找到 Bucket: {args.name}")
        sys.exit(1)
    secs = (args.retention_days or 0) * 86400
    bucket.retention_rules = [
        BucketRetentionRules(type="expire", every_seconds=secs)
    ]
    updated = buckets_api.update_bucket(bucket=bucket)
    print(f"✅ 更新成功: {updated.name} 保留策略 -> {_fmt_retention(updated)}")


def cmd_delete(client, args):
    if not args.yes:
        print("⚠️ 删除 Bucket 会清空其中所有数据且不可恢复。请加 --yes 确认。")
        sys.exit(1)
    buckets_api = client.buckets_api()
    bucket = buckets_api.find_bucket_by_name(args.name)
    if not bucket:
        print(f"❌ 未找到 Bucket: {args.name}")
        sys.exit(1)
    buckets_api.delete_bucket(bucket)
    print(f"✅ 已删除 Bucket: {args.name}")


def build_parser():
    parser = argparse.ArgumentParser(description="InfluxDB 2.x Bucket 管理")
    sub = parser.add_subparsers(dest="action", required=True)

    sub.add_parser("list", help="列出所有 bucket")

    p_get = sub.add_parser("get", help="查看 bucket 详情")
    p_get.add_argument("--name", required=True)

    p_create = sub.add_parser("create", help="创建 bucket")
    p_create.add_argument("--name", required=True)
    p_create.add_argument(
        "--retention-days", type=int, default=0, help="保留天数，0=永久"
    )

    p_update = sub.add_parser("update", help="更新保留策略")
    p_update.add_argument("--name", required=True)
    p_update.add_argument("--retention-days", type=int, default=0)

    p_delete = sub.add_parser("delete", help="删除 bucket")
    p_delete.add_argument("--name", required=True)
    p_delete.add_argument("--yes", action="store_true", help="确认删除")

    return parser


DISPATCH = {
    "list": cmd_list,
    "get": cmd_get,
    "create": cmd_create,
    "update": cmd_update,
    "delete": cmd_delete,
}


def main():
    args = build_parser().parse_args()
    try:
        with get_client() as client:
            DISPATCH[args.action](client, args)
    except InfluxDBError as exc:
        print(f"❌ InfluxDB 错误: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
