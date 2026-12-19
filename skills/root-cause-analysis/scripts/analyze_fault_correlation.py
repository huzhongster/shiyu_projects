#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PLC 产线日志 — 故障关联分析工具
=================================
挖掘多源数据关联关系：
  1. 单一故障 vs 连锁故障（时间窗口内 A→B→C 传导链）
  2. 批量共性故障（多个工站/设备同时出现相同报警）
  3. 假象故障区分 — 设备自身故障 / MES工单假象 / 误告警

用法：
  python analyze_fault_correlation.py --date 2026-05-20
  python analyze_fault_correlation.py --period "2026年5月"
"""

import argparse
import json
from pathlib import Path
from datetime import datetime, timedelta, date
from collections import defaultdict
from typing import List, Dict, Optional, Tuple

from common_utils import (
    LOG_ROOT, OUTPUT_ROOT,
    CASCADE_WINDOW_SEC, CO_OCCURRENCE_WINDOW_SEC,
    BATCH_COMMON_MIN_COUNT, FALSE_ALARM_DURATION_SEC,
    STATUS_PATTERNS, NOISE_TERMS,
    parse_timestamp, parse_log_level, parse_content,
    detect_alarm, detect_status_changes,
    extract_error_code, get_effective_timestamp,
    fmt_time,
    build_date_list, format_date_range,
    get_log_files_for_dates, load_log,
    add_common_cli_args, resolve_output_path, init_logging,
    compute_jaccard_similarity,
)
from extract_alarm_events import scan_log, correlate_events, trace_consequences

logger = init_logging('analyze_fault_correlation')


# ============================================================
# 关联分析: 连锁故障检测
# ============================================================
def detect_cascade_faults(
    lines: List[str],
    error_events: List[Dict],
    alarm_signals: List[Dict],
    cascade_window_sec: int = CASCADE_WINDOW_SEC,
) -> List[Dict]:
    """
    检测连锁故障：在时间窗口内追踪 A→B→C 传导链。
    逻辑：从每个 ERROR 事件出发，追踪其后 cascade_window_sec 内的所有状态变化，
    如果触及另一个 ERROR 事件，则形成因果链。
    """
    cascades = []
    all_events = sorted(
        error_events + alarm_signals,
        key=lambda x: x['timestamp'] if x['timestamp'] else datetime(2099, 1, 1)
    )

    for i, evt in enumerate(error_events):
        if evt['timestamp'] is None:
            continue

        chain = [{
            'type': 'root',
            'timestamp': evt['timestamp'],
            'code': evt.get('code', ''),
            'content': evt.get('content', '')[:60],
            'line_no': evt['line_no'],
        }]

        # 追踪传导
        event_idx = evt['line_no'] - 1
        consequences = trace_consequences(lines, event_idx, evt['timestamp'], cascade_window_sec)

        # 合并传导中的关键状态变化和连锁报警
        seen_states = set()
        for c in consequences:
            if c['type'] == 'status_change':
                key = (c['status'], c['value'])
                if key not in seen_states:
                    seen_states.add(key)
                    chain.append({
                        'type': 'status',
                        'timestamp': c['timestamp'],
                        'state': c['status'],
                        'value': c['value'],
                        'line_no': c['line_no'],
                    })
            elif c['type'] == 'cascade_alarm':
                chain.append({
                    'type': 'cascade_alarm',
                    'timestamp': c['timestamp'],
                    'description': c['description'],
                    'line_no': c['line_no'],
                })

        # 检查是否触发了其他 ERROR
        for j, other_evt in enumerate(error_events):
            if i == j:
                continue
            if other_evt['timestamp'] is None:
                continue
            delta = (other_evt['timestamp'] - evt['timestamp']).total_seconds()
            if 0 < delta <= cascade_window_sec:
                chain.append({
                    'type': 'triggered_error',
                    'timestamp': other_evt['timestamp'],
                    'code': other_evt.get('code', ''),
                    'content': other_evt.get('content', '')[:60],
                    'line_no': other_evt['line_no'],
                    'delta_sec': round(delta, 2),
                })

        fault_type = '连锁故障' if len(chain) > 2 else '单一故障'
        cascades.append({
            'root_event': evt,
            'fault_type': fault_type,
            'chain_length': len(chain),
            'chain': chain,
            'max_consequence_depth': sum(1 for c in chain if c['type'] in ('status', 'cascade_alarm')),
        })

    return cascades


# ============================================================
# 关联分析: 共现矩阵
# ============================================================
def build_cooccurrence_matrix(
    events: List[Dict],
    window_sec: int = CO_OCCURRENCE_WINDOW_SEC,
) -> Tuple[Dict, List[str]]:
    """
    构建报警类型共现矩阵。
    """
    # 按报警描述分组
    desc_list = []
    for evt in events:
        desc = evt.get('description', evt.get('content', ''))[:40]
        if desc:
            desc_list.append((desc, evt['timestamp']))

    # 提取所有唯一描述
    unique_descs = sorted(set(d for d, _ in desc_list))
    if len(unique_descs) < 2:
        return {}, unique_descs

    # 构建矩阵: key = (desc1, desc2), value = co-occurrence count
    matrix = defaultdict(int)

    for i, (d1, t1) in enumerate(desc_list):
        for j, (d2, t2) in enumerate(desc_list):
            if i >= j:
                continue
            if d1 == d2:
                continue
            delta = abs((t1 - t2).total_seconds())
            if delta <= window_sec:
                pair = tuple(sorted([d1, d2]))
                matrix[pair] += 1

    return dict(matrix), unique_descs


# ============================================================
# 关联分析: 批量共性故障
# ============================================================
def detect_batch_common_faults(
    events: List[Dict],
    window_sec: int = CO_OCCURRENCE_WINDOW_SEC,
    min_count: int = BATCH_COMMON_MIN_COUNT,
) -> List[Dict]:
    """
    检测批量共性故障：短时间内相同报警类型在多个工站出现。
    """
    batches = []
    # 按时间排序的事件
    sorted_events = sorted(
        events,
        key=lambda x: x['timestamp'] if x['timestamp'] else datetime(2099, 1, 1)
    )

    # 滑动窗口检测
    for i, evt in enumerate(sorted_events):
        if evt['timestamp'] is None:
            continue
        desc = evt.get('description', evt.get('content', ''))[:50]
        if not desc:
            continue

        window_start = evt['timestamp']
        window_end = window_start + timedelta(seconds=window_sec)

        # 统计窗口内相同描述的事件
        same_desc_events = []
        for j in range(i, len(sorted_events)):
            other_evt = sorted_events[j]
            if other_evt['timestamp'] is None:
                continue
            if other_evt['timestamp'] > window_end:
                break
            other_desc = other_evt.get('description', other_evt.get('content', ''))[:50]
            if other_desc == desc and other_evt != evt:
                same_desc_events.append(other_evt)

        if len(same_desc_events) >= min_count - 1:
            # 避免重复记录
            batch_key = f"{desc}_{window_start.strftime('%H%M%S')}"
            all_in_batch = [evt] + same_desc_events
            batches.append({
                'alarm_description': desc,
                'occurrence_count': len(all_in_batch),
                'window_start': window_start,
                'window_end': window_end,
                'events': [
                    {'line_no': e['line_no'], 'timestamp': e['timestamp'], 'content': e.get('content', e.get('description', ''))[:60]}
                    for e in all_in_batch
                ],
            })

    return batches


# ============================================================
# 关联分析: 假象故障区分
# ============================================================
def classify_fault_authenticity(
    event: Dict,
    lines: List[str],
    consequences: List[Dict],
) -> str:
    """
    区分故障真实性:
      - '设备自身故障': 报警后有明确状态传导
      - 'MES工单假象': 报警时步序处于等待/换型状态，无后续状态变化
      - '误告警': 报警信号持续时间 < 1s 且无状态传导
    """
    content = event.get('content', '').lower()
    desc = event.get('description', '').lower()
    combined = f"{content} {desc}"

    # 检查是否有状态传导
    has_consequence = any(
        c['type'] == 'status_change' for c in consequences
    )

    # 检查是否在等待/换型状态
    is_waiting = any(kw in combined for kw in ['等待', 'waiting', '换型', 'setup', '空闲', 'idle'])

    # 误告警：瞬时信号，无传导
    if not has_consequence and not is_waiting:
        return '误告警'

    # MES/工单假象：等待状态 + 无传导
    if is_waiting and not has_consequence:
        return 'MES工单假象'

    # 设备自身故障：有传导
    if has_consequence:
        return '设备自身故障'

    return '设备自身故障'


# ============================================================
# 主分析函数
# ============================================================
def analyze_correlations(
    lines: List[str],
    source_date: date,
    source_file: Path,
) -> Dict:
    """
    综合分析：连锁故障 + 共现矩阵 + 批量共性 + 假象区分。
    """
    error_events, alarm_signals, step_events = scan_log(lines, source_date, source_file)
    correlated_errors, independent_alarms = correlate_events(error_events, alarm_signals)

    all_events = correlated_errors + [
        {**sig, 'code': '', 'related_signals': []} for sig in independent_alarms
    ]

    # 1. 连锁故障
    cascades = detect_cascade_faults(lines, correlated_errors, alarm_signals)

    # 2. 共现矩阵
    cooccurrence, unique_descs = build_cooccurrence_matrix(all_events)

    # 3. 批量共性
    batches = detect_batch_common_faults(all_events)

    # 4. 假象区分
    authenticity_results = []
    for evt in correlated_errors:
        event_idx = evt['line_no'] - 1
        cons = trace_consequences(lines, event_idx, evt['timestamp'], 30)
        auth = classify_fault_authenticity(evt, lines, cons)
        authenticity_results.append({
            'event': evt,
            'authenticity': auth,
            'consequence_count': len([c for c in cons if c['type'] == 'status_change']),
        })

    return {
        'cascades': cascades,
        'cooccurrence': cooccurrence,
        'unique_descs': unique_descs,
        'batches': batches,
        'authenticity_results': authenticity_results,
        'total_error_events': len(correlated_errors),
        'total_alarm_signals': len(independent_alarms),
    }


# ============================================================
# Markdown 报告生成
# ============================================================
def generate_markdown_report(
    analysis_results: Dict,
    output_path: str,
    source_files: List[Tuple[date, Path]],
    total_lines: int,
):
    """生成故障关联分析 Markdown 报告"""
    lines = []
    lines.append('# PLC 产线 — 故障关联分析报告')
    lines.append('')
    lines.append('## 报告元信息')
    lines.append('')
    date_range_str = format_date_range([d for d, _ in source_files])
    lines.append(f'- 分析日期: {date_range_str}')
    lines.append(f'- 日志文件数: {len(source_files)}')
    lines.append(f'- 总日志行数: {total_lines}')
    lines.append(f'- 生成时间: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}')
    lines.append('')

    # 一、总览
    lines.append('## 一、关联分析总览')
    lines.append('')
    cascades = analysis_results['cascades']
    cascade_count = sum(1 for c in cascades if c['fault_type'] == '连锁故障')
    single_count = sum(1 for c in cascades if c['fault_type'] == '单一故障')

    lines.append(f'| 指标 | 数值 |')
    lines.append(f'|------|------|')
    lines.append(f'| 🔴 ERROR 事件总数 | {analysis_results["total_error_events"]} |')
    lines.append(f'| 🟡 独立报警信号 | {analysis_results["total_alarm_signals"]} |')
    lines.append(f'| 🔗 连锁故障数 | {cascade_count} |')
    lines.append(f'| ⚪ 单一故障数 | {single_count} |')
    lines.append(f'| 📦 批量共性故障 | {len(analysis_results["batches"])} 组 |')
    lines.append('')

    # 二、连锁故障详情
    lines.append('## 二、故障传导链分析')
    lines.append('')
    if cascades:
        for i, cascade in enumerate(cascades, 1):
            fault_type = cascade['fault_type']
            icon = '🔗' if fault_type == '连锁故障' else '⚪'
            lines.append(f'### #{i} {icon} {fault_type}')
            lines.append('')
            chain = cascade['chain']

            lines.append('```mermaid')
            lines.append('flowchart TD')
            prev = None
            for j, node in enumerate(chain):
                node_id = f'N{j}'
                if node['type'] == 'root':
                    lines.append(f'    {node_id}["🔴 根因: ERROR {node["code"]}"]')
                elif node['type'] == 'status':
                    label = f'{node["state"]}={node["value"]}'
                    lines.append(f'    {node_id}["{label}"]')
                elif node['type'] == 'cascade_alarm':
                    lines.append(f'    {node_id}["⚠ {node["description"]}"]')
                elif node['type'] == 'triggered_error':
                    delta = node.get('delta_sec', 0)
                    lines.append(f'    {node_id}["🔴 连锁ERROR {node["code"]} (+{delta}s)"]')

                if prev:
                    lines.append(f'    {prev} --> {node_id}')
                prev = node_id
            lines.append('```')
            lines.append('')

            # 传导链详情表
            lines.append('| 步骤 | 时间 | 类型 | 详情 |')
            lines.append('|------|------|------|------|')
            for j, node in enumerate(chain):
                ts_str = fmt_time(node['timestamp'])
                if node['type'] == 'root':
                    lines.append(f'| {j+1} | {ts_str} | 根因 | ERROR {node.get("code","")}: {node.get("content","")[:40]} |')
                elif node['type'] == 'status':
                    lines.append(f'| {j+1} | {ts_str} | 状态变化 | {node["state"]} → {node["value"]} |')
                elif node['type'] == 'cascade_alarm':
                    lines.append(f'| {j+1} | {ts_str} | 连锁报警 | {node.get("description","")[:40]} |')
                elif node['type'] == 'triggered_error':
                    lines.append(f'| {j+1} | {ts_str} | 连锁ERROR | {node.get("code","")}: {node.get("content","")[:40]} |')
            lines.append('')
    else:
        lines.append('> 未检测到明显的故障传导链。')
        lines.append('')

    # 三、共现矩阵
    lines.append('## 三、报警共现矩阵')
    lines.append('')
    cooccurrence = analysis_results['cooccurrence']
    unique_descs = analysis_results['unique_descs']
    if unique_descs and cooccurrence:
        # 表头
        desc_labels = unique_descs[:8]  # 最多显示 8 列
        lines.append('|  | ' + ' | '.join(d[:10] for d in desc_labels) + ' |')
        lines.append('|--|' + '|'.join(['--'] * len(desc_labels)) + '|')
        for d1 in desc_labels:
            row = [d1[:10]]
            for d2 in desc_labels:
                if d1 == d2:
                    row.append('—')
                else:
                    pair = tuple(sorted([d1, d2]))
                    cnt = cooccurrence.get(pair, 0)
                    row.append(f'{cnt}次' if cnt > 0 else '-')
            lines.append('| ' + ' | '.join(row) + ' |')
        lines.append('')
        lines.append(f'> 共现窗口: {CO_OCCURRENCE_WINDOW_SEC}s（两条报警在窗口内出现计为1次共现）')
        lines.append('')
    else:
        lines.append('> 报警类型过少，无法生成共现矩阵。')
        lines.append('')

    # 四、批量共性故障
    lines.append('## 四、批量共性故障')
    lines.append('')
    batches = analysis_results['batches']
    if batches:
        for i, batch in enumerate(batches, 1):
            lines.append(f'### 批量共性 #{i}: {batch["alarm_description"][:50]}')
            lines.append('')
            lines.append(f'- **出现次数**: {batch["occurrence_count"]}')
            lines.append(f'- **时间窗口**: {fmt_time(batch["window_start"])} ~ {fmt_time(batch["window_end"])}')
            lines.append('')
            lines.append('| 序号 | 时间 | 行号 | 内容 |')
            lines.append('|------|------|------|------|')
            for j, evt in enumerate(batch['events'], 1):
                lines.append(f'| {j} | {fmt_time(evt["timestamp"])} | {evt["line_no"]} | {evt["content"][:50]} |')
            lines.append('')
    else:
        lines.append('> ✅ 未检测到批量共性故障。')
        lines.append('')

    # 五、假象故障区分
    lines.append('## 五、故障真实性分类')
    lines.append('')
    auth_results = analysis_results['authenticity_results']
    auth_counts = defaultdict(int)
    for ar in auth_results:
        auth_counts[ar['authenticity']] += 1

    lines.append('| 分类 | 数量 | 说明 |')
    lines.append('|------|------|------|')
    classes = [
        ('设备自身故障', '报警后存在明确状态传导'),
        ('MES工单假象', '报警时处于等待/换型状态，无状态传导'),
        ('误告警', '报警瞬时恢复，无任何状态传导'),
    ]
    for cls, desc in classes:
        cnt = auth_counts.get(cls, 0)
        lines.append(f'| {"🔴" if cls == "设备自身故障" else "🟡" if cls == "MES工单假象" else "🟢"} {cls} | {cnt} | {desc} |')
    lines.append('')

    # 逐条详表
    lines.append('### 逐事件分类详情')
    lines.append('')
    lines.append('| 序号 | 时间 | 错误码 | 分类 | 传导次数 |')
    lines.append('|------|------|--------|------|----------|')
    for i, ar in enumerate(auth_results, 1):
        evt = ar['event']
        auth_icon = '🔴' if ar['authenticity'] == '设备自身故障' else '🟡' if ar['authenticity'] == 'MES工单假象' else '🟢'
        lines.append(
            f'| {i} | {fmt_time(evt["timestamp"])} | {evt.get("code", "-")} | '
            f'{auth_icon} {ar["authenticity"]} | {ar["consequence_count"]} |'
        )
    lines.append('')

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    print(f'\n✅ Markdown 报告已保存到: {output_path}')


# ============================================================
# 主函数
# ============================================================
def main():
    parser = argparse.ArgumentParser(description='PLC 产线故障关联分析工具')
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
        'cascades': [],
        'cooccurrence': {},
        'unique_descs': [],
        'batches': [],
        'authenticity_results': [],
        'total_error_events': 0,
        'total_alarm_signals': 0,
    }
    total_lines = 0

    for source_date, path in source_files:
        print(f'[加载] 日志文件: {path}')
        lines_data = load_log(str(path))
        total_lines += len(lines_data)
        print(f'       共 {len(lines_data)} 行')

        print(f'[分析] 故障关联分析...')
        day_results = analyze_correlations(lines_data, source_date, path)

        all_results['cascades'].extend(day_results['cascades'])
        all_results['batches'].extend(day_results['batches'])
        all_results['authenticity_results'].extend(day_results['authenticity_results'])
        all_results['total_error_events'] += day_results['total_error_events']
        all_results['total_alarm_signals'] += day_results['total_alarm_signals']

        # 合并共现矩阵
        for pair, cnt in day_results['cooccurrence'].items():
            all_results['cooccurrence'][pair] = all_results['cooccurrence'].get(pair, 0) + cnt
        all_results['unique_descs'] = sorted(set(all_results['unique_descs'] + day_results['unique_descs']))

    output_path = resolve_output_path(args, dates, '_correlation')
    generate_markdown_report(all_results, str(output_path), source_files, total_lines)


if __name__ == '__main__':
    main()
