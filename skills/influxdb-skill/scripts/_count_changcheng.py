#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统计 changcheng_line_ts 各 measurement 的总行数（按 field 汇总，去重）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from influx_client import get_client, INFLUXDB_ORG  # noqa: E402

BUCKET = "changcheng_line_ts"

FLUX = f'''
from(bucket: "{BUCKET}")
  |> range(start: 1970-01-01T00:00:00Z)
  |> filter(fn: (r) => r._measurement == "equipment_ts" or r._measurement == "equipment_ts_reject")
  |> keep(columns: ["_time", "_measurement", "_field", "_value"])
  |> group(columns: ["_measurement", "_field"])
  |> count(column: "_value")
'''

with get_client() as client:
    tables = client.query_api().query(FLUX, org=INFLUXDB_ORG)

rows = []
for table in tables:
    for rec in table.records:
        rows.append((rec.values.get("_measurement"), rec.values.get("_field"), rec.values.get("_value")))

seen = {}
for m, f, v in rows:
    seen[(m, f)] = v

print(f"{'measurement':<24}{'field':<16}{'行数':>12}")
print("-" * 54)
per_meas = {}
for (m, f), v in sorted(seen.items()):
    print(f"{m:<24}{f:<16}{v:>12,}")
    per_meas[m] = max(per_meas.get(m, 0), v)

print("-" * 54)
total = 0
for m, v in per_meas.items():
    print(f"{m:<40}{v:>12,}")
    total += v
print("-" * 54)
print(f"{'合计（按 measurement 记录数）':<40}{total:>12,}")
