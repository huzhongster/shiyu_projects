#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""导出 FS01 最近24小时完整数据到 CSV（含 tag 字段）"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from influx_client import get_client, INFLUXDB_ORG

flux = '''
from(bucket: "seat_line_data")
  |> range(start: -24h)
  |> filter(fn: (r) => r._measurement == "FS01")
  |> pivot(rowKey:["_time"], columnKey:["_field"], valueColumn:"_value")
'''

with get_client() as client:
    df = client.query_api().query_data_frame(flux, org=INFLUXDB_ORG)
    print("总记录数:", len(df))
    print("列:", list(df.columns))
    out = "log/output/fs01_recent_raw.csv"
    df.to_csv(out, index=False)
    print("已导出:", out)
