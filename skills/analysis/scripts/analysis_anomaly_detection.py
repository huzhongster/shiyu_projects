#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
异常检测脚本（简化版）
"""
import sys
import os
sys.path.insert(0, os.path.dirname(__file__))
from db_config import get_connection, VISION_STATIONS
import json
from datetime import datetime
from collections import defaultdict, Counter
import statistics
import math

def task_offset_anomaly_detection(sigma_threshold=3.0):
    conn = get_connection()
    cur = conn.cursor()
    sql_stations = """
        SELECT DISTINCT func_name
        FROM production_cycles
        WHERE (func_name LIKE '%偏移拍照%')
          AND vp_offset_type != 65535
    """
    cur.execute(sql_stations)
    stations = [r[0] for r in cur.fetchall()]
    all_anomalies = []
    for station in stations:
        sql_stats = """
            SELECT AVG(vp_offset_x), STDDEV(vp_offset_x),
                   AVG(vp_offset_y), STDDEV(vp_offset_y),
                   AVG(vp_offset_a), STDDEV(vp_offset_a),
                   COUNT(*)
            FROM production_cycles
            WHERE func_name = %s
              AND vp_offset_type != 65535
              AND vp_is_ok = 1
        """
        cur.execute(sql_stats, (station,))
        row = cur.fetchone()
        if not row or row[6] < 10:
            continue
        ax, sx, ay, sy, aa, sa, n = row
        sx, sy, sa = sx or 0, sy or 0, sa or 0
        if sx == 0 and sy == 0 and sa == 0:
            continue
        sql_anomaly = """
            SELECT id, log_date, cycle_start_datetime, func_name,
                   vp_offset_x, vp_offset_y, vp_offset_a, sn, nResult, vp_is_ok
            FROM production_cycles
            WHERE func_name = %s
              AND vp_offset_type != 65535
              AND vp_is_ok = 1
              AND (
                  (ABS(vp_offset_x - %s) > %s AND %s > 0)
                  OR (ABS(vp_offset_y - %s) > %s AND %s > 0)
                  OR (ABS(vp_offset_a - %s) > %s AND %s > 0)
              )
            ORDER BY cycle_start_datetime DESC
            LIMIT 50
        """
        params = [
            station,
            ax, sigma_threshold * sx, sx,
            ay, sigma_threshold * sy, sy,
            aa, sigma_threshold * sa, sa,
        ]
        cur.execute(sql_anomaly, params)
        anomaly_rows = cur.fetchall()
        for aid, ld, start, fn, ox, oy, oa, sn, nr, vp_ok in anomaly_rows:
            all_anomalies.append({
                "id": aid, "log_date": str(ld), "datetime": str(start),
                "func_name": fn, "sn": sn,
                "offset_x": round(ox, 4), "offset_y": round(oy, 4), "offset_a": round(oa, 4),
            })
    cur.close()
    conn.close()
    return all_anomalies

def main():
    results = {}
    try:
        results["task1_offset_anomaly"] = task_offset_anomaly_detection()
    except Exception as e:
        print(f"[ERROR] {e}")
    out_dir = os.path.join(os.path.dirname(__file__), "..", "..", "log", "output")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "analysis_anomaly_detection.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2, default=str)
    print(f"[OUTPUT] saved: {out_path}")

if __name__ == '__main__':
    main()
