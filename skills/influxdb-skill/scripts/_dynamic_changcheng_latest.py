#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""拉取 changcheng_line_ts 最新 100 条数据（equipment_ts + equipment_ts_reject 全部字段）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from influx_client import get_client, INFLUXDB_ORG  # noqa: E402

import pandas as pd  # noqa: E402

BUCKET = "changcheng_line_ts"
OUT_DIR = "log/output/7716be7b-014c-4a68-95aa-512d46adfc1e"
OUT_CSV = os.path.join(OUT_DIR, "changcheng_line_ts_latest100.csv")


def fetch(measurement: str, n: int = 100) -> pd.DataFrame:
    flux = f'''
from(bucket: "{BUCKET}")
  |> range(start: -365d)
  |> filter(fn: (r) => r._measurement == "{measurement}")
  |> keep(columns: ["_time", "_field", "_value"])
  |> group(columns: ["_field"])
  |> sort(columns: ["_time"], desc: true)
  |> limit(n: {n})
  |> map(fn: (r) => ({{r with _value: string(v: r._value)}}))
  |> group()
  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
  |> sort(columns: ["_time"], desc: true)
  |> limit(n: {n})
'''
    with get_client() as client:
        df = client.query_api().query_data_frame(flux, org=INFLUXDB_ORG)
    if isinstance(df, list):
        df = pd.concat(df, ignore_index=True) if df else pd.DataFrame()
    if df.empty:
        return df
    drop = [c for c in ["result", "table", "_start", "_stop", "_measurement"] if c in df.columns]
    df = df.drop(columns=drop)
    df.insert(1, "_measurement", measurement)
    return df


df_main = fetch("equipment_ts", 100)
df_rej = fetch("equipment_ts_reject", 100)

frames = [d for d in (df_main, df_rej) if not d.empty]
if not frames:
    print("查询无结果")
    sys.exit(0)

df = pd.concat(frames, ignore_index=True, sort=False)
df = df.sort_values("_time", ascending=False).head(100)

os.makedirs(OUT_DIR, exist_ok=True)
df.to_csv(OUT_CSV, index=False, encoding="utf-8-sig")

print(f"共 {len(df)} 行，{len(df.columns)} 列")
print("列名:", list(df.columns))
print(df.to_string(index=False))
print(f"\nCSV 已保存: {OUT_CSV}")
