"""
Production takt time analysis script (copied into skills for on-demand use).
"""
from __future__ import annotations
import sys
import os
sys.path.insert(0, os.path.dirname(__file__))
from db_config import get_connection, VISION_STATIONS, SCAN_STATIONS
import json
from datetime import datetime
from collections import defaultdict
import statistics
import math

# (content copied from top-level analysis/analysis_takt_time.py)

def task_avg_duration_by_station():
    conn = get_connection()
    cur = conn.cursor()
    sql = """
        SELECT func_name,
               COUNT(*) AS cnt,
               AVG(duration_ms) AS avg_ms,
               MIN(duration_ms) AS min_ms,
               MAX(duration_ms) AS max_ms,
               STDDEV(duration_ms) AS std_ms
        FROM production_cycles
        WHERE duration_ms > 0
          AND duration_ms < 600000
          AND func_name != ''
        GROUP BY func_name
        ORDER BY avg_ms DESC
    """
    cur.execute(sql)
    rows = cur.fetchall()
    cur.close()
    conn.close()
    results = []
    for func_name, cnt, avg_ms, min_ms, max_ms, std_ms in rows:
        std_ms = std_ms or 0
        results.append({
            "func_name": func_name,
            "count": cnt,
            "avg_ms": round(avg_ms, 1),
            "min_ms": round(min_ms, 1) if min_ms else 0,
            "max_ms": round(max_ms, 1) if max_ms else 0,
            "std_ms": round(std_ms, 1),
        })
    return results

def main():
    results = {}
    try:
        results["task1_avg_duration_by_station"] = task_avg_duration_by_station()
    except Exception as e:
        print(f"[ERROR] task1 failed: {e}")
    out_dir = os.path.join(os.path.dirname(__file__), "..", "..", "log", "output")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "analysis_takt_time.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2, default=str)
    print(f"[OUTPUT] saved: {out_path}")

if __name__ == '__main__':
    main()
