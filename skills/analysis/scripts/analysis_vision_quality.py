#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
视觉检测质量分析 (copied)
"""
import sys
import os
sys.path.insert(0, os.path.dirname(__file__))
from db_config import get_connection, VISION_STATIONS
import json
from datetime import datetime
from collections import defaultdict
import statistics
import math

def task_ng_rate_by_station():
    conn = get_connection()
    cur = conn.cursor()
    sql = """
        SELECT func_name,
               COUNT(*) AS total,
               SUM(CASE WHEN vp_is_ok = 0 THEN 1 ELSE 0 END) AS ng_count,
               SUM(CASE WHEN vp_offset_type = 2 THEN 1 ELSE 0 END) AS abnormal_offset_count
        FROM production_cycles
        WHERE func_name LIKE 'V%' OR func_name LIKE 'A%'
        GROUP BY func_name
        ORDER BY ng_count DESC
    """
    cur.execute(sql)
    rows = cur.fetchall()
    cur.close()
    conn.close()
    results = []
    for func_name, total, ng, abnormal in rows:
        ng_rate = ng / total * 100 if total > 0 else 0
        results.append({
            "func_name": func_name, "total": total, "ng_count": ng,
            "ng_rate_pct": round(ng_rate, 2), "abnormal_offset_count": abnormal,
        })
    return results

def main():
    results = {}
    try:
        results["task1_ng_rate_by_station"] = task_ng_rate_by_station()
    except Exception as e:
        print(f"[ERROR] {e}")
    out_dir = os.path.join(os.path.dirname(__file__), "..", "..", "log", "output")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "analysis_vision_quality.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2, default=str)
    print(f"[OUTPUT] saved: {out_path}")

if __name__ == '__main__':
    main()
