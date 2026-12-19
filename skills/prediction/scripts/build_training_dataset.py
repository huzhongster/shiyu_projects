#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Dataset builder (copied for skills)
"""
import sys
import os
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'analysis'))
from db_config import get_connection, VISION_STATIONS
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
import json

def fetch_production_cycles(start_date, end_date, func_name_filter=None):
    conn = get_connection()
    cur = conn.cursor()
    sql = """
        SELECT id, log_date, cycle_start_datetime, cycle_end_datetime,
               duration_ms, nCmd, nFuncNo, nFuncParam1, nFuncParam2,
               func_name,
               robot_x, robot_y, robot_z, robot_a, robot_b, robot_c,
               vp_station, vp_data_x, vp_data_y, vp_data_a,
               vp_scan_station,
               vp_is_ok, vp_offset_type,
               vp_offset_x, vp_offset_y, vp_offset_a,
               vp_step, sn, sn_step,
               nResult, step_start, step_end, ret_cmd,
               error_step, error_detail,
               manual_reinspect, manual_rescan_count, manual_ng,
               source_file
        FROM production_cycles
        WHERE log_date >= %s AND log_date <= %s
          AND func_name != ''
    """
    params = [start_date, end_date]
    cur.execute(sql, params)
    columns = [desc[0] for desc in cur.description]
    rows = [dict(zip(columns, row)) for row in cur.fetchall()]
    cur.close()
    conn.close()
    return rows

def main():
    print('dataset builder')

if __name__ == '__main__':
    main()
