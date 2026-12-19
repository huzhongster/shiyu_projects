#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PLC 产线日志 — 多维度根因分层溯源工具
=======================================
按四层模型对故障进行分层定位根因：
  1. 硬件层 — 电机/传感器/阀门/线路/模块故障
  2. 参数层 — 工艺参数漂移/PLC参数配置错误
  3. 工况层 — 负载过高/工序匹配异常/启停频次异常
  4. 运维层 — 保养逾期/配件老化/调试不当

用法：
  python trace_root_cause_layers.py --date 2026-05-20
  python trace_root_cause_layers.py --period "2026年5月"
"""

import argparse
import json
import re
from pathlib import Path
from datetime import datetime, timedelta, date
from collections import defaultdict
from typing import List, Dict, Optional, Tuple

from common_utils import (
    LOG_ROOT, OUTPUT_ROOT, CONTEXT_LINES, TRACKING_WINDOW_SEC,
    HARDWARE_KEYWORDS, PARAM_KEYWORDS, CONDITION_KEYWORDS, MAINTENANCE_KEYWORDS,
    DEVICE_LAYER_MAP,
    STATUS_PATTERNS,
    parse_timestamp, parse_log_level, parse_content,
    detect_alarm, detect_status_changes, detect_step_info,
    extract_error_code, get_effective_timestamp, extract_step_context,
    fmt_time,
    build_date_list, format_date_range,
    get_log_files_for_dates, load_log,
    add_common_cli_args, resolve_output_path, init_logging,
    classify_alarm_category, get_alarm_layer_name,
)
from extract_alarm_events import scan_log, correlate_events, trace_consequences

logger = init_logging('trace_root_cause_layers')


# ============================================================
# 分层证据收集
# ============================================================
def collect_hardware_evidence(lines: List[str], event_idx: int, context_window: int = 20) -> Dict:
    """
    在事件上下文中收集硬件层证据。
    """
    evidence = {'layer': '硬件层', 'score': 0.0, 'items': []}
    start = max(0, event_idx - context_window)
    end = min(len(lines), event_idx + context_window + 1)

    for i in range(start, end):
        content = parse_content(lines[i]).lower()
        matched_kw = []
        for kw in HARDWARE_KEYWORDS:
            if kw.lower() in content:
                matched_kw.append(kw)

        if matched_kw:
            evidence['items'].append({
                'line_no': i + 1,
                'offset': i - event_idx,
                'keywords': matched_kw,
                'content': lines[i].strip()[:120],
            })

    # 评分：证据条数越多 + 关键词越具体 → 分数越高
    if evidence['items']:
        evidence['score'] = min(1.0, len(evidence['items']) * 0.15 + 0.3)
    return evidence


def collect_parameter_evidence(lines: List[str], event_idx: int, context_window: int = 20) -> Dict:
    """
    在事件上下文中收集参数层证据（步序变化、数值突变）。
    """
    evidence = {'layer': '参数层', 'score': 0.0, 'items': []}
    start = max(0, event_idx - context_window)
    end = min(len(lines), event_idx + context_window + 1)

    for i in range(start, end):
        content = lines[i]
        content_parsed = parse_content(content)

        # 步序相关
        step_info = detect_step_info(content_parsed)
        if step_info:
            evidence['items'].append({
                'line_no': i + 1,
                'offset': i - event_idx,
                'type': 'step_change',
                'step_number': step_info.get('step_number', ''),
                'device': step_info.get('device', ''),
                'content': content.strip()[:120],
            })
            continue

        # 参数关键词
        matched_kw = []
        for kw in PARAM_KEYWORDS:
            if kw.lower() in content_parsed.lower():
                matched_kw.append(kw)
        if matched_kw:
            evidence['items'].append({
                'line_no': i + 1,
                'offset': i - event_idx,
                'type': 'parameter_keyword',
                'keywords': matched_kw,
                'content': content.strip()[:120],
            })

    if evidence['items']:
        evidence['score'] = min(1.0, len(evidence['items']) * 0.12 + 0.2)
    return evidence


def collect_condition_evidence(lines: List[str], event_idx: int, context_window: int = 20) -> Dict:
    """
    在事件上下文中收集工况层证据。
    """
    evidence = {'layer': '工况层', 'score': 0.0, 'items': []}
    start = max(0, event_idx - context_window)
    end = min(len(lines), event_idx + context_window + 1)

    for i in range(start, end):
        content_parsed = parse_content(lines[i]).lower()

        # 满料/负载信号
        status_changes = detect_status_changes(lines[i])
        for name, val in status_changes.items():
            if '满料' in name or 'load' in name.lower():
                evidence['items'].append({
                    'line_no': i + 1,
                    'offset': i - event_idx,
                    'type': 'load_signal',
                    'status_name': name,
                    'value': val,
                    'content': lines[i].strip()[:120],
                })

        # 关键词
        matched_kw = []
        for kw in CONDITION_KEYWORDS:
            if kw.lower() in content_parsed:
                matched_kw.append(kw)
        if matched_kw:
            evidence['items'].append({
                'line_no': i + 1,
                'offset': i - event_idx,
                'type': 'condition_keyword',
                'keywords': matched_kw,
                'content': lines[i].strip()[:120],
            })

    if evidence['items']:
        evidence['score'] = min(1.0, len(evidence['items']) * 0.1 + 0.25)
    return evidence


def collect_maintenance_evidence(
    error_events: List[Dict],
    current_event: Dict,
    all_dates: List[date],
) -> Dict:
    """
    在事件上下文中收集运维层证据。
    分析同类故障在历史时间上的频率变化趋势。
    """
    evidence = {'layer': '运维层', 'score': 0.0, 'items': []}
    current_code = current_event.get('code', '')
    current_desc = current_event.get('content', '')[:50]

    if not current_code:
        return evidence

    # 统计同类故障在分析范围内的出现次数
    same_code_events = [e for e in error_events if e.get('code') == current_code]
    occurrence_count = len(same_code_events)

    if occurrence_count > 1:
        # 计算时间间隔趋势
        timestamps = sorted([e['timestamp'] for e in same_code_events if e['timestamp']])
        if len(timestamps) >= 2:
            intervals = [(timestamps[i + 1] - timestamps[i]).total_seconds() / 3600
                         for i in range(len(timestamps) - 1)]
            avg_interval = sum(intervals) / len(intervals) if intervals else 0

            # 判断频率递增趋势
            freq_increasing = False
            if len(intervals) >= 3:
                first_half = sum(intervals[:len(intervals)//2]) / max(1, len(intervals)//2) if len(intervals) >= 4 else intervals[0]
                second_half = sum(intervals[len(intervals)//2:]) / max(1, len(intervals) - len(intervals)//2)
                freq_increasing = first_half > second_half  # 间隔变小 = 频率变高

            evidence['items'].append({
                'type': 'frequency_analysis',
                'occurrence_count': occurrence_count,
                'avg_interval_hours': round(avg_interval, 2),
                'frequency_increasing': freq_increasing,
                'detail': f'错误码 {current_code} 在范围内出现 {occurrence_count} 次，平均间隔 {avg_interval:.1f}h' +
                          ('，频率呈上升趋势（可能为老化/磨损）' if freq_increasing else ''),
            })

            if freq_increasing:
                evidence['score'] = min(0.9, 0.3 + occurrence_count * 0.1)
            else:
                evidence['score'] = min(0.5, occurrence_count * 0.08)
        else:
            evidence['score'] = 0.2

    # 检查是否在分析边界外也有历史（通过给定日期范围的大小）
    if len(all_dates) > 7:
        evidence['items'].append({
            'type': 'long_range_observation',
            'detail': f'分析范围 {len(all_dates)} 天，长期观察有助于判断老化趋势',
        })
        evidence['score'] = max(evidence['score'], 0.15)

    return evidence


# ============================================================
# 根因树构建
# ============================================================
def build_root_cause_tree(
    event: Dict,
    layer_evidence: Dict[str, Dict],
    consequences: List[Dict],
) -> Dict:
    """
    根据分层证据构建根因树。
    返回: {layer_ranking: [...], tree: {...}}
    """
    # 排序各层证据按分数
    sorted_layers = sorted(
        layer_evidence.values(),
        key=lambda e: e['score'],
        reverse=True
    )

    # 确定最可能的根因层
    primary_layer = sorted_layers[0] if sorted_layers else {'layer': '未知', 'score': 0.0}

    # 构建根因树节点
    tree = {
        'fault_description': event.get('content', '')[:80],
        'error_code': event.get('code', ''),
        'primary_root_cause': {
            'layer': primary_layer['layer'],
            'confidence': round(primary_layer['score'], 2),
            'evidence_count': len(primary_layer.get('items', [])),
        },
        'layers': {},
    }

    for layer_name, evidence in layer_evidence.items():
        tree['layers'][layer_name] = {
            'score': round(evidence['score'], 2),
            'evidence_count': len(evidence.get('items', [])),
            'key_evidence': [item for item in evidence.get('items', [])[:3]],
        }

    # 传导链
    chain = []
    for c in consequences[:6]:
        if c['type'] == 'status_change':
            chain.append({
                'type': 'status',
                'name': c['status'],
                'value': c['value'],
                'timestamp': c['timestamp'],
            })
        elif c['type'] == 'cascade_alarm':
            chain.append({
                'type': 'alarm',
                'description': c['description'],
                'timestamp': c['timestamp'],
            })
    tree['consequence_chain'] = chain

    return tree


# ============================================================
# 主分析函数
# ============================================================
def analyze_lines(
    lines: List[str],
    source_date: date,
    source_file: Path,
    all_dates: List[date],
) -> Tuple[List[Dict], List[Dict]]:
    """
    对一组日志行进行分层根因分析。
    """
    # 扫描事件
    error_events, alarm_signals, step_events = scan_log(lines, source_date, source_file)
    correlated_errors, independent_alarms = correlate_events(error_events, alarm_signals)

    all_events = correlated_errors + [
        {**sig, 'code': '', 'related_signals': []} for sig in independent_alarms
    ]

    root_cause_trees = []

    for event in correlated_errors:
        event_idx = event['line_no'] - 1  # 0-based

        # 收集各层证据
        hw_evidence = collect_hardware_evidence(lines, event_idx)
        param_evidence = collect_parameter_evidence(lines, event_idx)
        cond_evidence = collect_condition_evidence(lines, event_idx)
        maint_evidence = collect_maintenance_evidence(correlated_errors, event, all_dates)

        layer_evidence = {
            '硬件层': hw_evidence,
            '参数层': param_evidence,
            '工况层': cond_evidence,
            '运维层': maint_evidence,
        }

        # 追踪传导
        consequences = trace_consequences(lines, event_idx, event['timestamp'], TRACKING_WINDOW_SEC)

        # 构建根因树
        tree = build_root_cause_tree(event, layer_evidence, consequences)
        tree['event'] = {
            'line_no': event['line_no'],
            'timestamp': event['timestamp'],
            'code': event.get('code', ''),
            'content': event.get('content', ''),
        }
        root_cause_trees.append(tree)

    return root_cause_trees, all_events


# ============================================================
# Markdown 报告生成
# ============================================================
def generate_markdown_report(
    root_cause_trees: List[Dict],
    all_events: List[Dict],
    output_path: str,
    source_files: List[Tuple[date, Path]],
    total_lines: int,
):
    """生成分层根因分析 Markdown 报告"""
    lines = []
    lines.append('# PLC 产线 — 多维度根因分层溯源报告')
    lines.append('')
    lines.append('## 报告元信息')
    lines.append('')
    date_range_str = format_date_range([d for d, _ in source_files])
    lines.append(f'- 分析日期: {date_range_str}')
    lines.append(f'- 日志文件数: {len(source_files)}')
    lines.append(f'- 总日志行数: {total_lines}')
    lines.append(f'- 生成时间: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}')
    lines.append('')

    # 一、分层统计总览
    lines.append('## 一、分层根因统计总览')
    lines.append('')
    layer_stats = defaultdict(lambda: {'count': 0, 'avg_score': 0.0, 'total_score': 0.0})
    for tree in root_cause_trees:
        primary = tree.get('primary_root_cause', {})
        layer = primary.get('layer', '未知')
        score = primary.get('confidence', 0)
        layer_stats[layer]['count'] += 1
        layer_stats[layer]['total_score'] += score

    for layer in ['硬件层', '参数层', '工况层', '运维层', '未知']:
        if layer_stats[layer]['count'] > 0:
            layer_stats[layer]['avg_score'] = round(
                layer_stats[layer]['total_score'] / layer_stats[layer]['count'], 2
            )

    lines.append('| 根因层级 | 事件数 | 平均置信度 |')
    lines.append('|----------|--------|------------|')
    for layer_name in ['硬件层', '参数层', '工况层', '运维层']:
        if layer_stats[layer_name]['count'] > 0:
            icon = '🔩' if '硬件' in layer_name else '📐' if '参数' in layer_name else '⚙️' if '工况' in layer_name else '🔧'
            lines.append(
                f'| {icon} {layer_name} | {layer_stats[layer_name]["count"]} | '
                f'{layer_stats[layer_name]["avg_score"]:.0%} |'
            )
    lines.append('')

    # 二、逐事件根因分析
    lines.append('## 二、逐事件根因树分析')
    lines.append('')
    for i, tree in enumerate(root_cause_trees, 1):
        evt = tree.get('event', {})
        primary = tree.get('primary_root_cause', {})

        lines.append(f'### 事件 #{i} — 错误码 {evt.get("code", "")}')
        lines.append('')
        lines.append(f'- **时间**: {fmt_time(evt.get("timestamp"))}')
        lines.append(f'- **内容**: {evt.get("content", "")[:100]}')
        lines.append(f'- **主根因层**: {primary.get("layer", "未知")} (置信度: {primary.get("confidence", 0):.0%})')
        lines.append('')

        # 四层证据评分
        lines.append('#### 分层证据评分')
        lines.append('')
        lines.append('| 层级 | 证据条数 | 评分 | 评分条 |')
        lines.append('|------|----------|------|--------|')

        layer_order = ['硬件层', '参数层', '工况层', '运维层']
        for layer_name in layer_order:
            layer_data = tree.get('layers', {}).get(layer_name, {})
            cnt = layer_data.get('evidence_count', 0)
            score = layer_data.get('score', 0)
            bar = '█' * int(score * 20)
            lines.append(f'| {layer_name} | {cnt} | {score:.0%} | {bar} |')

        lines.append('')

        # 根因传导链（Mermaid）
        chain = tree.get('consequence_chain', [])
        if chain:
            lines.append('#### 故障传导链')
            lines.append('')
            lines.append('```mermaid')
            lines.append('flowchart TD')
            root_label = f'根因: {primary.get("layer", "")}'
            lines.append(f'    R["{root_label}"]')
            prev_node = 'R'
            for j, node in enumerate(chain[:6]):
                node_id = f'C{j+1}'
                if node['type'] == 'status':
                    label = f'{node["name"]}={node["value"]}'
                    lines.append(f'    {prev_node} --> {node_id}["{label}"]')
                else:
                    label = node.get('description', '')[:30]
                    lines.append(f'    {prev_node} --> {node_id}["⚠ {label}"]')
                prev_node = node_id
            lines.append('```')
            lines.append('')

        # 关键证据
        layers_data = tree.get('layers', {})
        for layer_name in layer_order:
            layer_data = layers_data.get(layer_name, {})
            key_evidence = layer_data.get('key_evidence', [])
            if key_evidence:
                lines.append(f'**{layer_name}关键证据**:')
                for ev in key_evidence:
                    lines.append(f'- L{ev.get("line_no", "")}: {ev.get("content", ev.get("detail", ""))[:100]}')
                lines.append('')

    # 三、总结
    lines.append('## 三、分析总结')
    lines.append('')

    # 找出最频繁的故障层
    dominant_layer = max(layer_stats.items(), key=lambda x: x[1]['count'])
    lines.append(f'- **主要故障层**: {dominant_layer[0]}（{dominant_layer[1]["count"]} 件）')
    lines.append(f'- **总事件数**: {len(root_cause_trees)}')
    lines.append(f'- **平均置信度**: 硬件层 {layer_stats["硬件层"]["avg_score"]:.0%} / '
                  f'参数层 {layer_stats["参数层"]["avg_score"]:.0%} / '
                  f'工况层 {layer_stats["工况层"]["avg_score"]:.0%} / '
                  f'运维层 {layer_stats["运维层"]["avg_score"]:.0%}')
    lines.append('')

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    print(f'\n✅ Markdown 报告已保存到: {output_path}')


# ============================================================
# 主函数
# ============================================================
def main():
    parser = argparse.ArgumentParser(description='PLC 产线多维度根因分层溯源工具')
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

    all_root_cause_trees = []
    all_events_combined = []
    total_lines = 0

    for source_date, path in source_files:
        print(f'[加载] 日志文件: {path}')
        lines_data = load_log(str(path))
        total_lines += len(lines_data)
        print(f'       共 {len(lines_data)} 行')

        print(f'[分析] 分层根因溯源...')
        trees, events = analyze_lines(lines_data, source_date, path, dates)
        all_root_cause_trees.extend(trees)
        all_events_combined.extend(events)

    print(f'\n[汇总] 共分析 {len(all_root_cause_trees)} 个事件')

    output_path = resolve_output_path(args, dates, '_layers')
    generate_markdown_report(all_root_cause_trees, all_events_combined, str(output_path), source_files, total_lines)


if __name__ == '__main__':
    main()
