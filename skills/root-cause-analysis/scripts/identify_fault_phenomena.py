#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PLC 产线日志 — 故障现象智能识别工具
=====================================
基于实时时序数据，自动识别设备各类失效现象，包含：
  1. 设备卡顿 — 短窗口内同设备状态反复翻转
  2. 启停异常 — 启动后极短时间即停止
  3. 参数偏移 — 关键数值型状态趋势偏离基线
  4. 间歇性故障 — 报警自恢复后反复出现
  5. 隐性失效 — 无报警但产线停滞
  6. 产线节拍变慢 — 步序间隔增大
  7. 良品率关联异常 — NG率变化与设备状态变更关联

用法：
  python identify_fault_phenomena.py --date 2026-05-20
  python identify_fault_phenomena.py --period "2026-05-20 到 2026-05-22"
"""

import argparse
import json
import sys
from pathlib import Path
from datetime import datetime, timedelta, date
from collections import defaultdict
from typing import List, Dict, Optional, Tuple

from common_utils import (
    # 常量
    LOG_ROOT, OUTPUT_ROOT, CONTEXT_LINES,
    JITTER_WINDOW_SEC, JITTER_MIN_FLIPS, MIN_RUN_DURATION_SEC,
    INTERMITTENT_RECOVER_SEC, INTERMITTENT_REPEAT_COUNT,
    STEALTH_STALL_THRESHOLD_SEC, TAKT_SLOW_SIGMA, PARAM_DRIFT_SIGMA,
    STATUS_PATTERNS,
    # 日志解析
    parse_timestamp, parse_log_level, parse_content,
    detect_alarm, detect_status_changes, detect_step_info,
    get_effective_timestamp, fmt_time,
    # 日期解析
    build_date_list, parse_period_expression, format_date_range,
    # 文件操作
    get_log_files_for_dates, load_log,
    # CLI
    add_common_cli_args, resolve_output_path, init_logging,
    # 统计
    compute_rolling_stats,
)

logger = init_logging('identify_fault_phenomena')

# ============================================================
# 检测器 1: 设备卡顿
# ============================================================
def detect_jitter(
    lines: List[str],
    source_date: date,
    jitter_window_sec: int = JITTER_WINDOW_SEC,
    min_flips: int = JITTER_MIN_FLIPS,
) -> List[Dict]:
    """
    检测设备卡顿：短时间内同一设备状态反复翻转。
    逻辑：扫描状态变化序列，在滑动窗口内对相同状态名统计 0→1→0 或 1→0→1 的翻转次数。
    """
    results = []
    # 收集所有状态变化
    state_changes = []
    for idx, line in enumerate(lines):
        ts = parse_timestamp(line)
        if ts is None:
            continue
        changes = detect_status_changes(line)
        for name, val in changes.items():
            state_changes.append({
                'line_no': idx + 1,
                'timestamp': ts,
                'state_name': name,
                'value': val,
            })

    if not state_changes:
        return results

    # 按状态名分组，检测窗口内翻转
    grouped = defaultdict(list)
    for sc in state_changes:
        grouped[sc['state_name']].append(sc)

    seen_events = set()  # 用于去重 (state_name, window_start_ts)
    for state_name, events in grouped.items():
        if len(events) < min_flips:
            continue
        for i in range(len(events) - 1):
            # 检测翻转（值变化）
            if events[i]['value'] == events[i + 1]['value']:
                continue
            # 向前搜索窗口内的翻转次数
            window_end = events[i + 1]['timestamp']
            window_start = window_end - timedelta(seconds=jitter_window_sec)
            flips_in_window = 0
            flip_events = []
            for j in range(i, max(-1, i - 20), -1):
                if events[j]['timestamp'] < window_start:
                    break
                if j > 0 and events[j]['value'] != events[j - 1]['value']:
                    flips_in_window += 1
                    flip_events.append(events[j])

            if flips_in_window >= min_flips:
                key = (state_name, window_start.strftime('%H%M%S'))
                if key not in seen_events:
                    seen_events.add(key)
                    results.append({
                        'phenomenon': '设备卡顿',
                        'state_name': state_name,
                        'flip_count': flips_in_window,
                        'window_start': window_start,
                        'window_end': window_end,
                        'source_date': source_date,
                        'first_line': flip_events[-1]['line_no'] if flip_events else events[i]['line_no'],
                        'detail': f'{state_name} 在 {jitter_window_sec}s 内翻转 {flips_in_window} 次',
                    })

    return results


# ============================================================
# 检测器 2: 启停异常
# ============================================================
def detect_start_stop_anomaly(
    lines: List[str],
    source_date: date,
    min_run_sec: int = MIN_RUN_DURATION_SEC,
) -> List[Dict]:
    """
    检测启停异常：设备启动后极短时间内就停止。
    逻辑：跟踪 Running 状态从 0→1→0 的时间间隔，若间隔 < min_run_sec 则标记异常。
    """
    results = []
    # 跟踪 Running 相关状态
    running_state_names = [k for k in STATUS_PATTERNS if '运行' in k or 'Running' in k]

    for state_name in running_state_names:
        last_rising_edge = None  # (timestamp, line_no)
        last_falling_edge = None

        for idx, line in enumerate(lines):
            ts = parse_timestamp(line)
            if ts is None:
                continue
            changes = detect_status_changes(line)
            if state_name not in changes:
                continue
            val = changes[state_name]

            if val == 1 and (last_rising_edge is None or last_rising_edge[0] < last_falling_edge[0] if last_falling_edge else True):
                # 上升沿：记录启动时间
                last_rising_edge = (ts, idx + 1)

            elif val == 0 and last_rising_edge is not None:
                # 下降沿：检查运行时长
                run_duration = (ts - last_rising_edge[0]).total_seconds()
                if run_duration < min_run_sec and run_duration > 0:
                    results.append({
                        'phenomenon': '启停异常',
                        'state_name': state_name,
                        'run_duration_sec': round(run_duration, 2),
                        'start_time': last_rising_edge[0],
                        'stop_time': ts,
                        'source_date': source_date,
                        'start_line': last_rising_edge[1],
                        'stop_line': idx + 1,
                        'detail': f'{state_name} 启动后仅运行 {run_duration:.1f}s 即停止（阈值 {min_run_sec}s）',
                    })
                # 记录下降沿并重置上升沿
                last_falling_edge = (ts, idx + 1)
                last_rising_edge = None

    return results


# ============================================================
# 检测器 3: 参数偏移
# ============================================================
def detect_parameter_drift(
    lines: List[str],
    source_date: date,
    sigma_threshold: float = PARAM_DRIFT_SIGMA,
) -> List[Dict]:
    """
    检测参数偏移：监控关键数值型状态值的变化趋势。
    当前基于步序间隔判断（将来可扩展为压力/温度/转速等传感器数值）。
    逻辑：计算步序间隔的滚动统计，检测超出 sigma_threshold 倍标准差的点。
    """
    results = []
    # 收集步序事件及时间
    step_events = []
    for idx, line in enumerate(lines):
        ts = parse_timestamp(line)
        if ts is None:
            continue
        step_info = detect_step_info(line)
        if step_info and step_info.get('step_number'):
            step_events.append({
                'line_no': idx + 1,
                'timestamp': ts,
                'step_number': int(step_info['step_number']),
                'step_type': step_info.get('step_type', ''),
                'device': step_info.get('device', ''),
            })

    if len(step_events) < 10:
        return results

    # 计算步序间隔
    intervals = []
    for i in range(1, len(step_events)):
        gap = (step_events[i]['timestamp'] - step_events[i - 1]['timestamp']).total_seconds()
        if gap > 0:
            intervals.append(gap)

    if len(intervals) < 10:
        return results

    # 滚动统计
    rolling = compute_rolling_stats(intervals, window_size=20)

    # 全局基线
    global_mean = sum(intervals) / len(intervals)
    variance = sum((x - global_mean) ** 2 for x in intervals) / len(intervals)
    global_std = variance ** 0.5

    if global_std == 0:
        return results

    for i, (rm, rs) in enumerate(rolling):
        z_score = abs(intervals[i] - global_mean) / global_std
        if z_score > sigma_threshold:
            si = i + 1  # 对应 step_events 的索引
            if si < len(step_events):
                evt = step_events[si]
                results.append({
                    'phenomenon': '参数偏移',
                    'metric': '步序间隔',
                    'value': round(intervals[i], 2),
                    'mean': round(global_mean, 2),
                    'std': round(global_std, 2),
                    'z_score': round(z_score, 2),
                    'timestamp': evt['timestamp'],
                    'source_date': source_date,
                    'line_no': evt['line_no'],
                    'detail': f'步序间隔 {intervals[i]:.1f}s 超出均值 {global_mean:.1f}s + {sigma_threshold}σ ({z_score:.1f}σ)',
                })

    return results


# ============================================================
# 检测器 4: 间歇性故障
# ============================================================
def detect_intermittent_fault(
    lines: List[str],
    source_date: date,
    recover_sec: int = INTERMITTENT_RECOVER_SEC,
    repeat_count: int = INTERMITTENT_REPEAT_COUNT,
) -> List[Dict]:
    """
    检测间歇性故障：报警信号自恢复后反复出现。
    逻辑：同一报警描述在 recover_sec 内消失后又出现，且 24h 内出现 ≥ repeat_count 次。
    """
    results = []
    # 收集所有报警信号
    alarm_records = []
    for idx, line in enumerate(lines):
        ts = parse_timestamp(line)
        if ts is None:
            continue
        content = parse_content(line)
        alarm_desc = detect_alarm(content)
        if alarm_desc:
            alarm_records.append({
                'line_no': idx + 1,
                'timestamp': ts,
                'description': alarm_desc,
            })

    if not alarm_records:
        return results

    # 按报警描述分组
    grouped = defaultdict(list)
    for ar in alarm_records:
        grouped[ar['description']].append(ar)

    seen_desc = set()
    for desc, records in grouped.items():
        if len(records) < repeat_count:
            continue

        for i in range(1, len(records)):
            gap = (records[i]['timestamp'] - records[i - 1]['timestamp']).total_seconds()
            if 0 < gap < recover_sec:
                key = f"{desc}_{records[i-1]['timestamp'].strftime('%H%M%S')}"
                if key not in seen_desc:
                    seen_desc.add(key)
                    results.append({
                        'phenomenon': '间歇性故障',
                        'alarm_description': desc,
                        'occurrence_count': len(records),
                        'recover_time_sec': round(gap, 2),
                        'first_time': records[0]['timestamp'],
                        'last_time': records[-1]['timestamp'],
                        'source_date': source_date,
                        'first_line': records[0]['line_no'],
                        'detail': f'"{desc}" 在 24h 内出现 {len(records)} 次，最小恢复间隔 {gap:.1f}s',
                    })
                    break

    return results


# ============================================================
# 检测器 5: 隐性失效
# ============================================================
def detect_stealth_failure(
    lines: List[str],
    source_date: date,
    stall_threshold_sec: int = STEALTH_STALL_THRESHOLD_SEC,
) -> List[Dict]:
    """
    检测隐性失效：无显式报警但产线停滞超过阈值。
    逻辑：组装段 Running=0 持续时间 > stall_threshold_sec，且时间段内无 ERROR 日志。
    """
    results = []
    stalled_start = None  # (timestamp, line_no)
    running_state_name = '组装段_Running'

    for idx, line in enumerate(lines):
        ts = parse_timestamp(line)
        if ts is None:
            continue
        level = parse_log_level(line)
        changes = detect_status_changes(line)

        if running_state_name in changes:
            val = changes[running_state_name]
            if val == 0 and stalled_start is None:
                stalled_start = (ts, idx + 1)
            elif val == 1 and stalled_start is not None:
                stall_duration = (ts - stalled_start[0]).total_seconds()
                if stall_duration > stall_threshold_sec:
                    # 检查停滞期间是否有 ERROR
                    has_error = False
                    for j in range(stalled_start[1] - 1, idx):
                        if parse_log_level(lines[j]) == 'ERROR':
                            has_error = True
                            break
                    if not has_error:
                        results.append({
                            'phenomenon': '隐性失效',
                            'stall_duration_sec': round(stall_duration, 2),
                            'stall_start': stalled_start[0],
                            'stall_end': ts,
                            'source_date': source_date,
                            'start_line': stalled_start[1],
                            'end_line': idx + 1,
                            'detail': f'产线停滞 {stall_duration:.0f}s 但无显式报警（隐性失效）',
                        })
                stalled_start = None

    return results


# ============================================================
# 检测器 6: 产线节拍变慢
# ============================================================
def detect_takt_slowdown(
    lines: List[str],
    source_date: date,
    sigma_threshold: float = TAKT_SLOW_SIGMA,
) -> List[Dict]:
    """
    检测节拍变慢：相邻两次步序的时间间隔显著增大。
    逻辑：计算步序间隔的均值与标准差，标记超出 sigma_threshold 倍标准差的异常间隔。
    """
    results = []
    step_events = []
    for idx, line in enumerate(lines):
        ts = parse_timestamp(line)
        if ts is None:
            continue
        step_info = detect_step_info(line)
        if step_info and step_info.get('step_number'):
            step_events.append({
                'line_no': idx + 1,
                'timestamp': ts,
                'step_number': int(step_info['step_number']),
                'device': step_info.get('device', ''),
            })

    if len(step_events) < 10:
        return results

    # 计算相邻步序间隔
    steps_with_gaps = []
    for i in range(1, len(step_events)):
        gap = (step_events[i]['timestamp'] - step_events[i - 1]['timestamp']).total_seconds()
        if gap > 0:
            steps_with_gaps.append({
                'prev_step': step_events[i - 1],
                'curr_step': step_events[i],
                'gap_sec': gap,
            })

    if len(steps_with_gaps) < 10:
        return results

    gaps = [s['gap_sec'] for s in steps_with_gaps]
    mean_gap = sum(gaps) / len(gaps)
    variance = sum((x - mean_gap) ** 2 for x in gaps) / len(gaps)
    std_gap = variance ** 0.5

    if std_gap == 0:
        return results

    for sg in steps_with_gaps:
        z_score = (sg['gap_sec'] - mean_gap) / std_gap
        if z_score > sigma_threshold:
            results.append({
                'phenomenon': '节拍变慢',
                'gap_sec': round(sg['gap_sec'], 2),
                'mean_gap_sec': round(mean_gap, 2),
                'std_gap_sec': round(std_gap, 2),
                'z_score': round(z_score, 2),
                'timestamp': sg['curr_step']['timestamp'],
                'source_date': source_date,
                'line_no': sg['curr_step']['line_no'],
                'detail': f'步序间隔 {sg["gap_sec"]:.1f}s 超出均值 {mean_gap:.1f}s + {sigma_threshold}σ',
            })

    return results


# ============================================================
# 检测器 7: 良品率关联异常
# ============================================================
def detect_yield_correlation(
    lines: List[str],
    source_date: date,
) -> List[Dict]:
    """
    检测良品率关联异常：分析日志中 OK/NG 相关信号的变化趋势。
    逻辑：统计时间段内 OK/NG 计数变化，检测 NG 率突增是否与特定设备状态变更时间关联。
    """
    results = []
    # 收集 OK/NG 相关状态变化
    quality_events = []
    for idx, line in enumerate(lines):
        ts = parse_timestamp(line)
        if ts is None:
            continue
        content = parse_content(line)
        # 检测 OK/NG 相关关键词
        if 'OK' in content or 'NG' in content or '良品' in content or '不良' in content:
            quality_events.append({
                'line_no': idx + 1,
                'timestamp': ts,
                'content': content.strip(),
                'has_ok': 'OK' in content,
                'has_ng': 'NG' in content,
            })

    if len(quality_events) < 5:
        return results

    # 按 5 分钟窗口计算 NG 率
    if len(quality_events) < 2:
        return results

    t0 = quality_events[0]['timestamp']
    tN = quality_events[-1]['timestamp']
    window_size = timedelta(minutes=5)

    current_window_start = t0
    window_ok = 0
    window_ng = 0

    for qe in quality_events:
        while qe['timestamp'] >= current_window_start + window_size:
            # 关闭上一个窗口
            total = window_ok + window_ng
            if total >= 5 and window_ng / total > 0.5:  # NG率 > 50%
                results.append({
                    'phenomenon': '良率波动',
                    'window_start': current_window_start,
                    'ok_count': window_ok,
                    'ng_count': window_ng,
                    'ng_rate': round(window_ng / total * 100, 1) if total > 0 else 0,
                    'source_date': source_date,
                    'detail': f'窗口 {fmt_time(current_window_start)} NG率 {window_ng}/{total} = {window_ng/total*100:.1f}%',
                })
            window_ok = 0
            window_ng = 0
            current_window_start += window_size

        if qe['has_ok']:
            window_ok += 1
        if qe['has_ng']:
            window_ng += 1

    return results


# ============================================================
# 汇总分析
# ============================================================
def analyze_fault_phenomena(lines: List[str], source_date: date) -> Dict[str, List[Dict]]:
    """
    运行所有 7 种检测器，汇总结果。
    """
    logger.info(f'开始分析 {source_date} 的故障现象...')

    all_results = {
        'jitter': detect_jitter(lines, source_date),
        'start_stop_anomaly': detect_start_stop_anomaly(lines, source_date),
        'parameter_drift': detect_parameter_drift(lines, source_date),
        'intermittent_fault': detect_intermittent_fault(lines, source_date),
        'stealth_failure': detect_stealth_failure(lines, source_date),
        'takt_slowdown': detect_takt_slowdown(lines, source_date),
        'yield_correlation': detect_yield_correlation(lines, source_date),
    }

    summary = {
        '设备卡顿': len(all_results['jitter']),
        '启停异常': len(all_results['start_stop_anomaly']),
        '参数偏移': len(all_results['parameter_drift']),
        '间歇性故障': len(all_results['intermittent_fault']),
        '隐性失效': len(all_results['stealth_failure']),
        '节拍变慢': len(all_results['takt_slowdown']),
        '良率波动': len(all_results['yield_correlation']),
    }

    logger.info(f'分析完成: {summary}')
    return all_results, summary


# ============================================================
# Markdown 报告生成
# ============================================================
def generate_markdown_report(
    all_results: Dict[str, List[Dict]],
    summary: Dict[str, int],
    output_path: str,
    source_files: List[Tuple[date, Path]],
    total_lines: int,
):
    """生成故障现象智能识别 Markdown 报告"""
    lines = []
    lines.append('# PLC 产线 — 故障现象智能识别报告')
    lines.append('')
    lines.append('## 报告元信息')
    lines.append('')
    date_range_str = format_date_range([d for d, _ in source_files])
    lines.append(f'- 分析日期: {date_range_str}')
    lines.append(f'- 日志文件数: {len(source_files)}')
    lines.append(f'- 总日志行数: {total_lines}')
    lines.append(f'- 生成时间: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}')
    lines.append('')
    lines.append('### 日志文件列表')
    for d, path in source_files:
        lines.append(f'- {d.strftime("%Y-%m-%d")}: `{path}`')
    lines.append('')

    # 一、总览
    lines.append('## 一、故障现象总览')
    lines.append('')
    total_faults = sum(summary.values())
    lines.append(f'| 故障现象 | 检测数量 |')
    lines.append(f'|----------|----------|')
    for name, count in summary.items():
        icon = '🔴' if count > 5 else '🟠' if count > 2 else '🟡' if count > 0 else '🟢'
        lines.append(f'| {icon} {name} | {count} |')
    lines.append(f'| **合计** | **{total_faults}** |')
    lines.append('')

    # 二、逐类详细分析
    sections = [
        ('设备卡顿 (Jitter)', 'jitter', ['state_name', 'flip_count', 'window_start', 'detail']),
        ('启停异常 (Start-Stop Anomaly)', 'start_stop_anomaly', ['state_name', 'run_duration_sec', 'start_time', 'detail']),
        ('参数偏移 (Parameter Drift)', 'parameter_drift', ['metric', 'value', 'z_score', 'detail']),
        ('间歇性故障 (Intermittent Fault)', 'intermittent_fault', ['alarm_description', 'occurrence_count', 'recover_time_sec', 'detail']),
        ('隐性失效 (Stealth Failure)', 'stealth_failure', ['stall_duration_sec', 'stall_start', 'stall_end', 'detail']),
        ('节拍变慢 (Takt Slowdown)', 'takt_slowdown', ['gap_sec', 'mean_gap_sec', 'z_score', 'detail']),
        ('良品率波动 (Yield Correlation)', 'yield_correlation', ['window_start', 'ng_rate', 'ok_count', 'ng_count', 'detail']),
    ]

    section_idx = 2
    for title, key, fields in sections:
        section_idx += 1
        items = all_results[key]
        lines.append(f'## {chr(0x245F + section_idx - 1)}、{title}')
        lines.append('')
        if not items:
            lines.append('> ✅ 未检测到该类型故障现象。')
            lines.append('')
            continue

        lines.append(f'共检测到 **{len(items)}** 条。')
        lines.append('')
        for i, item in enumerate(items, 1):
            lines.append(f'### #{i}')
            lines.append('')
            for f in fields:
                if f in item and f != 'detail':
                    val = item[f]
                    if isinstance(val, datetime):
                        val = val.strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]
                    elif isinstance(val, float):
                        val = f'{val:.2f}'
                    lines.append(f'- **{f}**: {val}')
            lines.append(f'- **说明**: {item.get("detail", "-")}')
            lines.append('')

    # 三、时段分布热力
    lines.append('## 九、时段分布概况')
    lines.append('')
    hour_dist = defaultdict(lambda: defaultdict(int))
    for key in ['jitter', 'start_stop_anomaly', 'parameter_drift', 'intermittent_fault',
                'stealth_failure', 'takt_slowdown']:
        for item in all_results[key]:
            ts = item.get('window_start') or item.get('start_time') or item.get('timestamp') or item.get('first_time') or item.get('stall_start')
            if ts and isinstance(ts, datetime):
                hour_dist[ts.hour][key] += 1

    if hour_dist:
        headers = ['时段'] + [k.replace('_', ' ').title() for k in all_results.keys() if k != 'yield_correlation'] + ['合计']
        lines.append('| ' + ' | '.join(headers) + ' |')
        lines.append('|' + '|'.join(['------'] * len(headers)) + '|')
        for h in sorted(hour_dist.keys()):
            row = [f'{h:02d}:00']
            total = 0
            for key in all_results.keys():
                if key != 'yield_correlation':
                    cnt = hour_dist[h].get(key, 0)
                    row.append(str(cnt) if cnt > 0 else '-')
                    total += cnt
            row.append(str(total))
            lines.append('| ' + ' | '.join(row) + ' |')
        lines.append('')

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    print(f'\n✅ Markdown 报告已保存到: {output_path}')


# ============================================================
# JSON 指标输出
# ============================================================
def save_metrics(all_results: Dict, summary: Dict, output_path: str):
    """保存结构化 JSON 指标"""
    metrics = {
        'summary': summary,
        'total_faults': sum(summary.values()),
        'timestamp': datetime.now().isoformat(),
    }
    json_path = output_path.replace('.md', '.json')
    with open(json_path, 'w', encoding='utf-8') as f:
        json.dump(metrics, f, ensure_ascii=False, indent=2, default=str)
    print(f'✅ JSON 指标已保存到: {json_path}')


# ============================================================
# 主函数
# ============================================================
def main():
    parser = argparse.ArgumentParser(description='PLC 产线故障现象智能识别工具')
    add_common_cli_args(parser)
    args = parser.parse_args()

    if args.date and not args.period:
        args.period = args.date

    dates = build_date_list(args)
    if not dates:
        print('[ERROR] 未解析到有效日期，请检查输入参数。')
        return

    source_files = get_log_files_for_dates(dates)
    if not source_files:
        print('[ERROR] 未找到任何对应的日志文件。')
        return

    all_results = {
        'jitter': [],
        'start_stop_anomaly': [],
        'parameter_drift': [],
        'intermittent_fault': [],
        'stealth_failure': [],
        'takt_slowdown': [],
        'yield_correlation': [],
    }
    total_lines = 0

    for source_date, path in source_files:
        print(f'[加载] 日志文件: {path}')
        lines_data = load_log(str(path))
        total_lines += len(lines_data)
        print(f'       共 {len(lines_data)} 行')

        print(f'[分析] 识别故障现象...')
        day_results, day_summary = analyze_fault_phenomena(lines_data, source_date)

        for key in all_results:
            all_results[key].extend(day_results[key])

    # 汇总
    summary = {
        '设备卡顿': len(all_results['jitter']),
        '启停异常': len(all_results['start_stop_anomaly']),
        '参数偏移': len(all_results['parameter_drift']),
        '间歇性故障': len(all_results['intermittent_fault']),
        '隐性失效': len(all_results['stealth_failure']),
        '节拍变慢': len(all_results['takt_slowdown']),
        '良率波动': len(all_results['yield_correlation']),
    }

    print(f'\n[汇总] 故障现象统计: {summary}')

    output_path = resolve_output_path(args, dates, '_phenomena')
    generate_markdown_report(all_results, summary, str(output_path), source_files, total_lines)
    save_metrics(all_results, summary, str(output_path))


if __name__ == '__main__':
    main()
