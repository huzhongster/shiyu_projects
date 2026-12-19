#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FS01 全维度数据分析脚本
分析维度：节拍、状态、报警、操作员、产出、时间模式、异常检测
"""
import sys, os, json
from collections import Counter, defaultdict
from datetime import datetime, timezone

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
for p in [_THIS_DIR, os.path.join(_THIS_DIR, '../_shared'),
          os.path.join(_THIS_DIR, '../../influxdb-skill/scripts')]:
    if p not in sys.path:
        sys.path.insert(0, p)

from seat_device_query import SeatDeviceQuery

q = SeatDeviceQuery()
LOOKBACK = "-24h"

def fetch(field, limit=200000):
    return q.query_device_timerange('FS01', LOOKBACK, fields=[field], limit=limit)

def stats(vals):
    if not vals:
        return None
    n = len(vals)
    mean = sum(vals)/n
    var = sum((x-mean)**2 for x in vals)/n
    sd = var**0.5
    return {'count': n, 'mean': round(mean,2), 'sd': round(sd,2),
            'min': round(min(vals),2), 'max': round(max(vals),2),
            'p25': round(sorted(vals)[int(n*0.25)],2),
            'p50': round(sorted(vals)[int(n*0.5)],2),
            'p75': round(sorted(vals)[int(n*0.75)],2),
            'p95': round(sorted(vals)[int(n*0.95)],2)}

report = {}
report['device'] = 'FS01'
report['device_name'] = '坐垫散件上料预定位工位'
report['lookback'] = LOOKBACK
report['generated_at'] = datetime.now(timezone.utc).isoformat()

# ========== 1. 节拍分析 ==========
ct = fetch('cycle_time_s')
ct_vals = [r['_value'] for r in ct]
report['cycle_time'] = stats(ct_vals)
# 节拍异常检测（3σ）
if ct_vals:
    mean = report['cycle_time']['mean']
    sd = report['cycle_time']['sd']
    anomalies = [r for r in ct if abs(r['_value']-mean) > 3*sd]
    report['cycle_time_anomalies_3sigma'] = {
        'count': len(anomalies),
        'threshold': round(3*sd,2),
        'samples': [{'time': str(r['_time']), 'value': r['_value'], 'status': r.get('status'), 'alarm': r.get('alarm_code')} for r in anomalies[:20]]
    }

# ========== 2. 状态分析 ==========
status_counter = Counter()
alarm_counter = Counter()
operator_counter = Counter()
hourly_ct = defaultdict(list)
hourly_status = defaultdict(Counter)
for r in ct:
    status_counter[r.get('status','UNKNOWN')] += 1
    alarm_counter[r.get('alarm_code','0.0')] += 1
    operator_counter[r.get('operator_id','UNKNOWN')] += 1
    hr = r['_time'].hour
    hourly_ct[hr].append(r['_value'])
    hourly_status[hr][r.get('status','UNKNOWN')] += 1

report['status_distribution'] = dict(status_counter)
report['alarm_distribution'] = dict(alarm_counter)
report['operator_distribution'] = dict(operator_counter)

# 状态占比
total = sum(status_counter.values())
report['status_pct'] = {k: round(v/total*100,2) for k,v in status_counter.items()}

# ========== 3. 报警分析 ==========
# 非0报警码
nonzero_alarms = {k:v for k,v in alarm_counter.items() if k not in ('0.0','0')}
report['nonzero_alarm_codes'] = nonzero_alarms
report['nonzero_alarm_total'] = sum(nonzero_alarms.values())

# ========== 4. 产出分析 ==========
load = fetch('load_count')
if load:
    load_vals = [r['_value'] for r in load]
    report['load_count'] = {
        'latest': load_vals[-1],
        'min': min(load_vals), 'max': max(load_vals),
        'first': load_vals[0],
        'delta_24h': round(load_vals[-1]-load_vals[0],0)
    }

# ========== 5. 时间模式分析（按小时节拍均值） ==========
report['hourly_cycle_mean'] = {str(h): round(sum(v)/len(v),2) for h,v in sorted(hourly_ct.items())}
report['hourly_status'] = {str(h): dict(c) for h,c in sorted(hourly_status.items())}

# ========== 6. 状态字段分析（夹具/物料/安全门） ==========
for f in ['fixture_clamped','part_present_left','part_present_right','safety_door_closed']:
    recs = fetch(f)
    if recs:
        vals = [r['_value'] for r in recs]
        report[f] = {
            'count': len(vals),
            'mean': round(sum(vals)/len(vals),4),
            'min': min(vals), 'max': max(vals),
            'zero_count': sum(1 for v in vals if v==0)
        }

# ========== 7. 节拍稳定性（CV变异系数） ==========
if ct_vals:
    mean = report['cycle_time']['mean']
    sd = report['cycle_time']['sd']
    report['cycle_time_cv'] = round(sd/mean*100,2) if mean else None

# 输出
out_path = '/log/output/fs01_full_analysis.json'
os.makedirs(os.path.dirname(out_path), exist_ok=True)
with open(out_path, 'w', encoding='utf-8') as f:
    json.dump(report, f, ensure_ascii=False, indent=2, default=str)
print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
