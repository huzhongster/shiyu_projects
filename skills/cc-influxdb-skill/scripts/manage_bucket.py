#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长城压铸 —— InfluxDB bucket 管理（列出 / 详情 / 创建 / 删除）。

**危险操作默认只预演**：``--delete`` 必须同时给 ``--yes`` 和
``--confirm-name <bucket>``，两个都对上才真正执行。
创建时的保留期 / 分片组取自 ``conf/ts_sink.json``，不写死常量。

示例
----
    python3 manage_bucket.py --list
    python3 manage_bucket.py --describe changcheng_line_ts
    python3 manage_bucket.py --create changcheng_line_ts_5m --retention-days 365 --yes
    python3 manage_bucket.py --delete changcheng_line_ts_5m            # 只预演
    python3 manage_bucket.py --delete changcheng_line_ts_5m --yes \\
        --confirm-name changcheng_line_ts_5m                            # 真删
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parents[1] / "_shared"))

from cc_env import get_client, influx_settings, load_sink_conf, redact   # noqa: E402
from cc_report import fmt_table                                          # noqa: E402

SECONDS_PER_DAY = 86400


def _conf_retention() -> Dict[str, Any]:
    conf = load_sink_conf()
    influx = conf.get("influxdb") or {}
    return {
        "retentionDays": influx.get("retentionDays"),
        "shardGroupDurationHours": influx.get("shardGroupDurationHours"),
        "bucket": influx.get("bucket"),
    }


def _fmt_seconds(sec: Any) -> str:
    try:
        s = int(sec)
    except (TypeError, ValueError):
        return "—"
    if s <= 0:
        return "∞（永久）"
    d = s / SECONDS_PER_DAY
    return f"{s} s ≈ {d:.0f} 天"


def list_buckets(client, org: str) -> List[Dict[str, Any]]:
    out = []
    for b in client.buckets_api().find_buckets(org=org).buckets or []:
        out.append({
            "name": b.name,
            "id": b.id,
            "retention": _fmt_seconds(b.retention_rules[0].every_seconds
                                      if b.retention_rules else 0),
            "retentionSeconds": (b.retention_rules[0].every_seconds
                                 if b.retention_rules else 0),
            "shardGroupSeconds": (b.retention_rules[0].shard_group_duration_seconds
                                  if b.retention_rules else None),
            "createdAt": (b.created_at.strftime("%Y-%m-%d %H:%M:%S")
                          if getattr(b, "created_at", None) else "—"),
        })
    out.sort(key=lambda x: x["name"])
    return out


def describe_bucket(client, org: str, name: str) -> Optional[Dict[str, Any]]:
    b = client.buckets_api().find_bucket_by_name(name)
    if b is None:
        return None
    rr = b.retention_rules[0] if b.retention_rules else None
    return {
        "name": b.name,
        "id": b.id,
        "orgID": b.org_id,
        "retentionSeconds": getattr(rr, "every_seconds", None),
        "retention": _fmt_seconds(getattr(rr, "every_seconds", 0) if rr else 0),
        "shardGroupDurationSeconds": getattr(rr, "shard_group_duration_seconds", None),
        "createdAt": (b.created_at.strftime("%Y-%m-%d %H:%M:%S")
                      if getattr(b, "created_at", None) else "—"),
        "updatedAt": (b.updated_at.strftime("%Y-%m-%d %H:%M:%S")
                      if getattr(b, "updated_at", None) else "—"),
    }


def create_bucket(client, org: str, name: str, *, retention_days: int,
                  shard_hours: int) -> Dict[str, Any]:
    from influxdb_client import Bucket, BucketRetentionRules
    every = int(retention_days) * SECONDS_PER_DAY if retention_days else 0
    rule = BucketRetentionRules(type="expire", every_seconds=every,
                               shard_group_duration_seconds=int(shard_hours) * 3600)
    b = client.buckets_api().create_bucket(
        bucket=Bucket(name=name, org_id=_org_id(client, org), retention_rules=[rule]))
    return {"name": b.name, "id": b.id, "retentionSeconds": every,
            "retention": _fmt_seconds(every)}


def _org_id(client, org: str) -> str:
    o = client.organizations_api().find_organizations(org=org)
    if not o:
        raise RuntimeError(f"组织不存在：{org}")
    return o[0].id


def main(argv: Optional[List[str]] = None) -> int:
    st = influx_settings()
    conf = _conf_retention()

    ap = argparse.ArgumentParser(
        prog="manage_bucket.py",
        description="长城压铸 InfluxDB bucket 管理（危险操作默认预演）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--list", action="store_true", help="列出所有 bucket")
    g.add_argument("--describe", metavar="NAME", default=None, help="查看单个 bucket 详情")
    g.add_argument("--create", metavar="NAME", default=None, help="创建 bucket")
    g.add_argument("--delete", metavar="NAME", default=None, help="删除 bucket（默认只预演）")
    ap.add_argument("--retention-days", type=int, default=None,
                    help=f"保留天数（默认取 ts_sink.json：{conf['retentionDays']}）")
    ap.add_argument("--shard-hours", type=int, default=None,
                    help=f"分片组时长（默认取 ts_sink.json：{conf['shardGroupDurationHours']}）")
    ap.add_argument("--yes", action="store_true", help="确认执行（否则只预演）")
    ap.add_argument("--confirm-name", default=None,
                    help="二次确认：必须与 --delete 的目标同名")
    ap.add_argument("--json", action="store_true", help="JSON 输出")
    args = ap.parse_args(argv)

    retention_days = args.retention_days if args.retention_days is not None \
        else (conf["retentionDays"] or 365)
    shard_hours = args.shard_hours if args.shard_hours is not None \
        else (conf["shardGroupDurationHours"] or 168)

    print(f"# InfluxDB {st.url} · org={st.org} · token={redact(st.token)}", file=sys.stderr)
    client = get_client()
    try:
        if args.list:
            rows = list_buckets(client, st.org)
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2))
                return 0
            print(fmt_table([[r["name"], r["retention"], r["shardGroupSeconds"],
                              r["createdAt"]] for r in rows],
                            ["name", "retention", "shardGroupSec", "createdAt"]))
            print(f"\n共 {len(rows)} 个 bucket（业务桶：{conf['bucket']} 与其 _1m 降采样桶）")
            return 0

        if args.describe:
            info = describe_bucket(client, st.org, args.describe)
            if info is None:
                print(f"[ERROR] bucket 不存在：{args.describe}", file=sys.stderr)
                return 2
            if args.json:
                print(json.dumps(info, ensure_ascii=False, indent=2))
            else:
                for k, v in info.items():
                    print(f"{k:28} {v}")
            return 0

        if args.create:
            if not args.yes:
                print("[预演] 将创建 bucket：")
                print(f"  name              {args.create}")
                print(f"  retentionDays     {retention_days}（{retention_days * SECONDS_PER_DAY} s）")
                print(f"  shardGroupHours   {shard_hours}")
                print("\n加 --yes 才能真正创建。")
                return 0
            info = create_bucket(client, st.org, args.create,
                                 retention_days=retention_days, shard_hours=shard_hours)
            print(json.dumps(info, ensure_ascii=False, indent=2) if args.json else
                  f"已创建 bucket：{info['name']}（保留 {info['retention']}，id={info['id']}）")
            return 0

        # --delete
        target = describe_bucket(client, st.org, args.delete)
        if target is None:
            print(f"[ERROR] bucket 不存在：{args.delete}", file=sys.stderr)
            return 2
        if not args.yes or args.confirm_name != args.delete:
            print("[预演] 将**永久删除** bucket：")
            for k, v in target.items():
                print(f"  {k:26} {v}")
            print(f"\n  该操作不可撤销，桶内全部时序数据会同 DROP 一起消失。")
            print(f"  确认请加：--yes --confirm-name {args.delete}")
            return 0
        client.buckets_api().delete_bucket(bucket_id=target["id"])
        print(f"已删除 bucket：{args.delete}（id={target['id']}）")
        return 0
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
