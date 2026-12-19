#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PLC设备产线日志 — 报警异常事件提取 & 时间线分析工具
========================================================
功能：
  1. 从UTF-8编码的PLC日志中提取所有报警/异常事件
  2. 分析每个事件前后时间线的状态变化
  3. 追踪报警的传导链条（一个报警触发了哪些后续后果）
  4. 输出结构化分析报告

用法：
  python extract_alarm_events.py --date 2026-05-20
  python extract_alarm_events.py --period "2026年5月"

重构说明：
  公共解析函数已迁移至 common_utils.py，本文件通过 import 复用。
"""

import argparse
import re
from pathlib import Path
from datetime import datetime, timedelta, date
from collections import defaultdict
from typing import List, Dict, Optional, Tuple

# 从公共工具模块导入复用函数
from common_utils import (
    # 常量
    CONTEXT_LINES,
    TRACKING_WINDOW_SEC,
    # 正则模式
    ALARM_SIGNAL_PATTERNS,
    STATUS_PATTERNS,
    STEP_PATTERNS,
    NOISE_TERMS,
    # 日志行解析
    parse_timestamp,
    parse_log_level,
    parse_content,
    detect_alarm,
    detect_status_changes,
    detect_step_info,
    extract_error_code,
    get_effective_timestamp,
    extract_step_context,
    fmt_time,
    # 数据结构
    AlarmEvent,
    StateTransition,
    # 日期解析
    build_date_list,
    # 文件操作
    get_log_files_for_dates,
    load_log,
    # 分类
    classify_alarm_priority,
)

# ============================================================
# 核心分析函数
# ============================================================

def get_context(lines: List[str], idx: int, n: int) -> List[str]:
    """
    获取指定索引附近的 n 行上下文。

    Args:
        lines: 日志行列表（0-indexed）
        idx: 事件发生的行索引
        n: 取前后各 n 行（如果 idx 靠近开头/结尾，则取尽可能多的行）

    Returns:
        上下文行列表
    """
    start = max(0, idx - n)
    end = min(len(lines), idx + n + 1)
    return lines[start:end]


def scan_log(lines: List[str], source_date: date, source_file: Path) -> Tuple[List[dict], List[dict], List[dict]]:
    """
    扫描日志文件，提取所有报警事件、报警信号和步序事件。
    """
    error_events = []
    alarm_signals = []
    step_events = []

    for idx, line in enumerate(lines):
        level = parse_log_level(line)
        content = parse_content(line)
        ts = parse_timestamp(line)
        if ts is None:
            ts = get_effective_timestamp(lines, idx)

        if level in ('ERROR', 'WARN'):
            code = extract_error_code(line)
            error_events.append({
                'line_no': idx + 1, 'timestamp': ts,
                'level': level, 'code': code or '',
                'content': content, 'description': content[:100],
                'source_date': source_date, 'source_file': str(source_file),
                'lines': lines, 'related_signals': [],
                'step_context': extract_step_context(lines, idx),
            })

        alarm_desc = detect_alarm(line)
        if alarm_desc:
            alarm_signals.append({
                'line_no': idx + 1, 'timestamp': ts,
                'level': 'ALARM', 'code': '',
                'content': content, 'description': alarm_desc,
                'source_date': source_date, 'source_file': str(source_file),
                'lines': lines,
            })

        step_info = detect_step_info(line)
        if step_info:
            step_info['line_no'] = idx + 1
            step_info['timestamp'] = ts
            step_info['source_date'] = source_date
            step_info['source_file'] = str(source_file)
            step_events.append(step_info)

    return error_events, alarm_signals, step_events


def correlate_events(
    error_events: List[dict], alarm_signals: List[dict], window_sec: float = 5.0,
) -> Tuple[List[dict], List[dict]]:
    """关联报警信号与 ERROR 事件，返回 (增强后的error_events, 独立alarm_signals)。"""
    independent_alarms = []
    for sig in alarm_signals:
        sig_ts = sig.get('timestamp')
        if sig_ts is None:
            independent_alarms.append(sig)
            continue
        best_err, best_delta = None, float('inf')
        for err in error_events:
            err_ts = err.get('timestamp')
            if err_ts is None:
                continue
            delta = abs((sig_ts - err_ts).total_seconds())
            if delta <= window_sec and delta < best_delta:
                best_delta, best_err = delta, err
        if best_err is not None:
            best_err['related_signals'].append(sig)
        else:
            independent_alarms.append(sig)
    return error_events, independent_alarms


def trace_consequences(
    lines: List[str], start_idx: int, start_ts: datetime, window_sec: float = 30.0,
) -> List[dict]:
    """追踪报警事件后 window_sec 秒内的传导后果（状态变化 + 连锁报警）。"""
    consequences = []
    end_time = start_ts + timedelta(seconds=window_sec)
    for i in range(start_idx + 1, len(lines)):
        ts = parse_timestamp(lines[i])
        if ts is None:
            ts = get_effective_timestamp(lines, i)
        if ts and ts > end_time:
            break
        for status_name, value in detect_status_changes(lines[i]).items():
            consequences.append({
                'type': 'status_change', 'timestamp': ts,
                'line_no': i + 1, 'status': status_name, 'value': value,
            })
        alarm_desc = detect_alarm(lines[i])
        if alarm_desc:
            consequences.append({
                'type': 'cascade_alarm', 'timestamp': ts,
                'line_no': i + 1, 'description': alarm_desc,
            })
    return consequences


def generate_markdown_report(
    error_events: List[dict],
    independent_alarms: List[dict],
    output_path: str,
    source_files: List[Tuple[date, Path]],
    total_lines: int,
    step_events: List[dict] = None,
):
    """生成 Markdown 分析报告"""
    if step_events is None:
        step_events = []
    lines = []
    lines.append('# PLC 设备产线日志 — 报警异常事件分析报告')
    lines.append('')
    lines.append('## 报告元信息')
    lines.append('')
    lines.append(f'- 分析日期范围: {", ".join([d.strftime("%Y-%m-%d") for d, _ in source_files])}')
    lines.append(f'- 总日志行数: {total_lines}')
    lines.append(f'- 生成时间: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}')
    lines.append('')
    lines.append('### 日志文件')
    for d, path in source_files:
        lines.append(f'- {d.strftime("%Y-%m-%d")}: {path}')
    lines.append('')

    lines.append('## 一、报警异常事件总览')
    lines.append('')
    lines.append(f'- ERROR 级别事件: {len(error_events)} 条')
    lines.append(f'- 独立报警信号: {len(independent_alarms)} 条')
    lines.append(f'- 合计: {len(error_events) + len(independent_alarms)} 条')
    lines.append('')

    lines.append('## 二、事件时间线一览')
    lines.append('')
    lines.append('| 序号 | 时间 | 日期 | 级别 | 错误码 | 事件描述 |')
    lines.append('|------|------|------|------|--------|----------|')
    seq = 0
    for evt in error_events:
        seq += 1
        code = evt['code'] or '-'
        lines.append(f'| {seq} | {fmt_time(evt["timestamp"])} | {evt["source_date"].strftime("%Y-%m-%d") } | ERROR | {code} | {evt["content"][:40]} |')
    for sig in independent_alarms:
        seq += 1
        lines.append(f'| {seq} | {fmt_time(sig["timestamp"])} | {sig["source_date"].strftime("%Y-%m-%d") } | ALARM | - | {sig["description"][:40]} |')
    lines.append('')

    lines.append('## 三、ERROR 级别事件详细分析')
    lines.append('')
    for idx, evt in enumerate(error_events, 1):
        lines.append(f'### ERROR 事件 #{idx} — 错误码={evt["code"]}')
        lines.append('')
        lines.append(f'- 日期: {evt["source_date"].strftime("%Y-%m-%d")}')
        lines.append(f'- 时间: {fmt_time(evt["timestamp"])}')
        lines.append(f'- 日志文件: {evt["source_file"]}')
        lines.append(f'- 位置: 第 {evt["line_no"]} 行')
        lines.append(f'- 内容: {evt["content"]}')
        lines.append('')
        if evt['related_signals']:
            lines.append('- 关联报警信号:')
            for sig in evt['related_signals']:
                lines.append(f'  - [{fmt_time(sig["timestamp"])}] {sig["description"]}')
            lines.append('')

        lines.append('- 事件前上下文:')
        lines.append('')
        lines.append('```')
        ctx_before = get_context(evt['lines'], evt['line_no'] - 1, CONTEXT_LINES)
        for cline in ctx_before:
            lines.append(cline)
        lines.append('```')
        lines.append('')

        lines.append('- 事件后上下文:')
        lines.append('')
        lines.append('```')
        ctx_after = get_context(evt['lines'], evt['line_no'], CONTEXT_LINES)
        for cline in ctx_after:
            lines.append(cline)
        lines.append('```')
        lines.append('')

        lines.append('- 传导后果追踪:')
        lines.append('')
        consequences = trace_consequences(evt['lines'], evt['line_no'] - 1, evt['timestamp'], TRACKING_WINDOW_SEC)
        if consequences:
            seen = set()
            unique_cons = []
            for c in consequences:
                key = (fmt_time(c['timestamp']), c.get('status', c.get('description', '')))
                if key not in seen:
                    seen.add(key)
                    unique_cons.append(c)
            for c in unique_cons:
                ts_str = fmt_time(c['timestamp'])
                if c['type'] == 'status_change':
                    status_name_parts = c['status'].split('_')
                    readable = ' → '.join(status_name_parts)
                    if c['value'] == 0:
                        lines.append(f'  - [{ts_str}] ⬇ {readable} 变为 0 (停止/关闭)')
                    elif c['value'] == 1:
                        lines.append(f'  - [{ts_str}] ⬆ {readable} 变为 1 (触发/激活)')
                elif c['type'] == 'cascade_alarm':
                    lines.append(f'  - [{ts_str}] ⚠ 连锁报警: {c["description"]}')
        else:
            lines.append(f'  - (事件后 {TRACKING_WINDOW_SEC} 秒内未检测到明显传导后果)')
        lines.append('')

        # 步序上下文
        lines.append('- 报警时刻步序上下文:')
        lines.append('')
        step_ctx = extract_step_context(evt['lines'], evt['line_no'] - 1, context_window=20)
        if step_ctx:
            lines.append('| 相对位置 | 行号 | 时间 | 步序类型 | 步序号 | 设备 |')
            lines.append('|----------|------|------|----------|--------|------|')
            for s in step_ctx:
                offset_str = f'报警前{-s["offset"]}行' if s['offset'] < 0 else f'报警后{s["offset"]}行' if s['offset'] > 0 else '报警行'
                ts_str = fmt_time(s.get('timestamp'))
                lines.append(f'| {offset_str} | {s["line_no"]} | {ts_str} | {s.get("step_type", "-")} | {s.get("step_number", "-")} | {s.get("device", "-")} |')
        else:
            lines.append(f'  - (报警前后 20 行内未检测到步序信息)')
        lines.append('')

        lines.append('- 分析小结:')
        if evt['code'] == '243':
            lines.append('  - 原因: 自动上盖右工位安全光幕被触发（可能是操作员误入或异物遮挡）')
            lines.append('  - 传导: AutoCover右暂停 → 组装段Alarm=1 → 组装段Running=0（全线停机）')
            lines.append('  - 处理: 需检查光幕区域是否有人/物，清除后复位')
        elif evt['code'] == '108':
            lines.append('  - 原因: Heatsink工站安全光幕I10.5被感应（人员/物体进入光幕安全区）')
            lines.append('  - 传导: Heatink报警=1 → Heatink暂停=1 → 安全光幕检测=0')
            lines.append('  - 处理: 检查Heatsink光幕I10.5区域，清除遮挡后复位')
        elif evt['code'] == '587':
            lines.append('  - 原因: 机器人4 Unload夹抓异常预压感应（夹具传感器误触发或机械卡滞）')
            lines.append('  - 传导: 测试段报警字触发 → 需要停机复位操作（硬故障，需人工干预）')
            lines.append('  - 处理: 必须到现场检查机器人4 Unload夹具，确认无卡料后执行停机复位')
        else:
            lines.append(f'  - 未知错误码 {evt["code"]}，建议查阅设备手册')
        lines.append('')

    lines.append('## 四、独立报警信号（非ERROR级别）分析')
    lines.append('')
    alarm_groups = defaultdict(list)
    for sig in independent_alarms:
        alarm_groups[sig['description']].append(sig)
    for desc, sigs in alarm_groups.items():
        lines.append(f'- **{desc}**（共 {len(sigs)} 次）')
        for sig in sigs:
            lines.append(f'  - [{fmt_time(sig["timestamp"])}] 第 {sig["line_no"]} 行')
    lines.append('')

    lines.append('## 五、完整时间线汇总')
    lines.append('')
    all_events = []
    for evt in error_events:
        all_events.append({
            'ts': evt['timestamp'],
            'type': 'ERROR',
            'code': evt['code'],
            'desc': evt['content'][:80],
            'line': evt['line_no'],
        })
    for sig in independent_alarms:
        all_events.append({
            'ts': sig['timestamp'],
            'type': 'ALARM',
            'code': '-',
            'desc': sig['description'],
            'line': sig['line_no'],
        })
    all_events.sort(key=lambda x: x['ts'] if x['ts'] else datetime(2099, 1, 1))

    for evt in all_events:
        marker = 'ERROR' if evt['type'] == 'ERROR' else 'ALARM'
        lines.append(f'- [{fmt_time(evt["ts"])}] [{marker}] 错误码:{evt["code"]} 第 {evt["line"]} 行 {evt["desc"]}')
    lines.append('')

    lines.append('## 六、统计汇总')
    lines.append('')
    lines.append(f'- ERROR 事件总数: {len(error_events)}')
    lines.append(f'- 独立报警信号总数: {len(independent_alarms)}')
    lines.append(f'- 总异常事件数: {len(all_events)}')
    lines.append('')

    hour_dist = defaultdict(int)
    for evt in all_events:
        if evt['ts']:
            hour_dist[evt['ts'].hour] += 1
    if hour_dist:
        lines.append('### 按小时分布')
        for h in sorted(hour_dist.keys()):
            lines.append(f'- {h:02d}:00 — {hour_dist[h]} 条')
        lines.append('')

    code_dist = defaultdict(int)
    for evt in error_events:
        code = evt['code'] or '-'
        code_dist[code] += 1
    if code_dist:
        lines.append('### 错误码分布')
        for code, cnt in sorted(code_dist.items(), key=lambda item: str(item[0])):
            lines.append(f'- 错误码 {code}: {cnt} 次')
        lines.append('')

    # ================================================
    # 七、报警代码步序追溯
    # ================================================
    if step_events:
        lines.append('## 七、报警代码步序追溯')
        lines.append('')
        lines.append('> 以下按时间先后顺序列出所有报警/异常事件及其触发时的 PLC 步序上下文，还原当日产线故障完整时间线。')
        lines.append('')
        lines.append('| 步序 | 时间 | 报警代码 | 级别 | 报警描述 | 触发设备/工位 | PLC 步序号 | 产线状态 | 持续/恢复 |')
        lines.append('|------|------|----------|------|----------|---------------|------------|----------|-----------|')

        # 合并所有事件并按时间排序
        all_step_events = []
        for evt in error_events:
            if evt['timestamp']:
                # 查找该事件前后最近的步序
                step_ctx = extract_step_context(evt['lines'], evt['line_no'] - 1, context_window=15)
                nearest_step = None
                for s in step_ctx:
                    if s['offset'] <= 0:  # 取报警行及之前的步序
                        nearest_step = s
                all_step_events.append({
                    'ts': evt['timestamp'],
                    'type': 'ERROR',
                    'code': evt['code'] or '-',
                    'desc': evt['content'][:50],
                    'line': evt['line_no'],
                    'step_number': nearest_step.get('step_number', '-') if nearest_step else '-',
                    'step_device': nearest_step.get('device', '-') if nearest_step else '-',
                })
        for sig in independent_alarms:
            if sig['timestamp']:
                step_ctx = extract_step_context(sig['lines'], sig['line_no'] - 1, context_window=15)
                nearest_step = None
                for s in step_ctx:
                    if s['offset'] <= 0:
                        nearest_step = s
                all_step_events.append({
                    'ts': sig['timestamp'],
                    'type': 'ALARM',
                    'code': '-',
                    'desc': sig['description'][:50],
                    'line': sig['line_no'],
                    'step_number': nearest_step.get('step_number', '-') if nearest_step else '-',
                    'step_device': nearest_step.get('device', '-') if nearest_step else '-',
                })

        all_step_events.sort(key=lambda x: x['ts'] if x['ts'] else datetime(2099, 1, 1))

        seq = 0
        prev_ts = None
        for evt in all_step_events:
            seq += 1
            level_icon = '🔴 ERROR' if evt['type'] == 'ERROR' else '🟡 ALARM'
            # 计算持续时间（与下一事件的时间差，仅作参考）
            duration = ''
            if evt['ts']:
                # 简单估算：如果是级联事件（与上一条 < 2s），则是级联
                if prev_ts and (evt['ts'] - prev_ts).total_seconds() < 2:
                    duration = '级联传导'
                else:
                    duration = '—'
            prev_ts = evt['ts']
            lines.append(
                f'| {seq} | {fmt_time(evt["ts"])} | {evt["code"]} | {level_icon} | {evt["desc"]} | {evt["step_device"]} | Step-{evt["step_number"]} | — | {duration} |'
            )
        lines.append('')
        lines.append('> **步序追溯说明**：')
        lines.append('> - **步序**：当日所有报警/异常事件的全局序号，按时间升序排列')
        lines.append('> - **PLC 步序号**：报警触发时 PLC 程序所处的 Step 编号，用于精确定位故障发生在哪个工艺步骤')
        lines.append('> - **级联关系**：若多个报警在 2 秒内相继触发，标注为"级联传导"，根因是第一个触发的 ERROR 事件')
        lines.append('')

        # 步序事件时间线汇总
        lines.append('### 7.1 完整步序时间线')
        lines.append('')
        # 合并步序事件和报警事件
        step_timeline = []
        for s in step_events:
            if s.get('timestamp'):
                step_timeline.append({
                    'ts': s['timestamp'],
                    'type': 'STEP',
                    'desc': f'{s.get("step_type", "")} {s.get("step_number", "")} {s.get("device", "")}'.strip(),
                    'line': s['line_no'],
                })
        for evt in all_step_events:
            step_timeline.append({
                'ts': evt['ts'],
                'type': evt['type'],
                'desc': evt['desc'],
                'code': evt['code'],
                'line': evt['line'],
            })

        step_timeline.sort(key=lambda x: x['ts'] if x['ts'] else datetime(2099, 1, 1))

        for item in step_timeline:
            if item['type'] == 'STEP':
                lines.append(f'- [{fmt_time(item["ts"])}] 📍 **步序**: {item["desc"]} (第{item["line"]}行)')
            elif item['type'] == 'ERROR':
                lines.append(f'- [{fmt_time(item["ts"])}] 🔴 **ERROR {item["code"]}**: {item["desc"]} (第{item["line"]}行)')
            else:
                lines.append(f'- [{fmt_time(item["ts"])}] 🟡 **ALARM**: {item["desc"]} (第{item["line"]}行)')
        lines.append('')

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))

    print(f'\n✅ Markdown 报告已保存到: {output_path}')


# ============================================================
# 生成报告
# ============================================================
def generate_report(
    error_events: List[dict],
    independent_alarms: List[dict],
    output_path: str,
    source_files: List[Tuple[date, Path]],
    total_lines: int,
):
    """生成完整的分析报告"""

    with open(output_path, 'w', encoding='utf-8') as f:
        def w(s=''):
            f.write(s + '\n')
            print(s)

        w('=' * 90)
        w('   PLC 设备产线日志 — 报警异常事件提取 & 时间线分析报告')
        w('   分析日期范围: ' + ', '.join([d.strftime('%Y-%m-%d') for d, _ in source_files]))
        w('   日志文件:')
        for d, path in source_files:
            w('     - ' + str(path))
        w(f'   总日志行数: {total_lines}')
        w('   生成时间: ' + datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
        w('=' * 90)

        # ================================================
        # 一、事件概览
        # ================================================
        w()
        w('━' * 90)
        w('  一、报警异常事件总览')
        w('━' * 90)
        w()
        w(f'  ERROR 级别事件:  {len(error_events)} 条')
        w(f'  独立报警信号:    {len(independent_alarms)} 条')
        w(f'  合计:            {len(error_events) + len(independent_alarms)} 条')
        w()

        # 时间线概览表
        w('  【事件时间线一览】')
        w(f'  {"序号":>4s}  {"时间":<16s}  {"级别":<6s}  {"错误码":<6s}  {"事件描述"}')
        w(f'  {"─"*4}  {"─"*16}  {"─"*6}  {"─"*6}  {"─"*50}')

        seq = 0
        for evt in error_events:
            seq += 1
            code = evt['code'] or '-'
            w(f'  {seq:>4d}  {fmt_time(evt["timestamp"]):<16s}  {evt["source_date"].strftime("%Y-%m-%d"):<12s}  {"ERROR":<6s}  {code:<6s}  {evt["content"][:60]}')
        for sig in independent_alarms:
            seq += 1
            w(f'  {seq:>4d}  {fmt_time(sig["timestamp"]):<16s}  {sig["source_date"].strftime("%Y-%m-%d"):<12s}  {"ALARM":<6s}  {"-":<6s}  {sig["description"][:60]}')
        w()

        # ================================================
        # 二、ERROR级别事件详细分析
        # ================================================
        w()
        w('━' * 90)
        w('  二、ERROR 级别事件 — 逐条详细分析')
        w('━' * 90)

        for idx, evt in enumerate(error_events, 1):
            w()
            w('  █' * 45)
            w(f'  █  ERROR 事件 #{idx}: 错误码={evt["code"]}')
            w(f'  █  日期: {evt["source_date"].strftime("%Y-%m-%d")}')
            w(f'  █  时间: {fmt_time(evt["timestamp"])}')
            w(f'  █  位置: 第 {evt["line_no"]} 行')
            w(f'  █  日志文件: {evt["source_file"]}')
            w(f'  █  内容: {evt["content"]}')
            w('  █' * 45)
            w()

            # 关联的报警信号
            if evt['related_signals']:
                w('  【关联报警信号】（触发前 5 秒内）')
                for sig in evt['related_signals']:
                    w(f'    [{fmt_time(sig["timestamp"])}] {sig["description"]}')
                w()

            # 事件前上下文
            w(f'  【事件前 {CONTEXT_LINES} 行上下文】')
            w('  ──────────────────────────────────────────────────────────────')
            ctx_before = get_context(evt['lines'], evt['line_no'] - 1, CONTEXT_LINES)
            for cline in ctx_before:
                w(f'  {cline}')
            w('  ──────────────────────────────────────────────────────────────')
            w()

            # 事件后上下文
            w(f'  【事件后 {CONTEXT_LINES} 行上下文】')
            w('  ──────────────────────────────────────────────────────────────')
            ctx_after = get_context(evt['lines'], evt['line_no'], CONTEXT_LINES)
            for cline in ctx_after:
                w(f'  {cline}')
            w('  ─────────────────────────────────────────────────────────────────')
            w()

            # 传导后果追踪
            w(f'  【报警传导后果追踪】（事件后 {TRACKING_WINDOW_SEC} 秒内）')
            w('  ──────────────────────────────────────────────────────────────')
            consequences = trace_consequences(evt['lines'], evt['line_no'] - 1, evt['timestamp'], TRACKING_WINDOW_SEC)
            if consequences:
                # 去重
                seen = set()
                unique_cons = []
                for c in consequences:
                    key = (fmt_time(c['timestamp']), c.get('status', c.get('description', '')))
                    if key not in seen:
                        seen.add(key)
                        unique_cons.append(c)

                for c in unique_cons:
                    ts_str = fmt_time(c['timestamp'])
                    if c['type'] == 'status_change':
                        status_name_parts = c['status'].split('_')
                        readable = ' → '.join(status_name_parts)
                        if c['value'] == 0:
                            w(f'    [{ts_str}] ⬇ {readable} 变为 0 (停止/关闭)')
                        elif c['value'] == 1:
                            w(f'    [{ts_str}] ⬆ {readable} 变为 1 (触发/激活)')
                    elif c['type'] == 'cascade_alarm':
                        w(f'    [{ts_str}] ⚠ 连锁报警: {c["description"]}')
            else:
                w(f'    (事件后 {TRACKING_WINDOW_SEC} 秒内未检测到明显传导后果)')
            w()

            # 小结
            w('  【分析小结】')
            if evt['code'] == '243':
                w('    原因: 自动上盖右工位安全光幕被触发（可能是操作员误入或异物遮挡）')
                w('    传导: AutoCover右暂停 → 组装段Alarm=1 → 组装段Running=0（全线停机）')
                w('    处理: 需检查光幕区域是否有人/物，清除后复位')
            elif evt['code'] == '108':
                w('    原因: Heatsink工站安全光幕I10.5被感应（人员/物体进入光幕安全区）')
                w('    传导: Heatink报警=1 → Heatink暂停=1 → 安全光幕检测=0')
                w('    处理: 检查Heatsink光幕I10.5区域，清除遮挡后复位')
            elif evt['code'] == '587':
                w('    原因: 机器人4 Unload夹抓异常预压感应（夹具传感器误触发或机械卡滞）')
                w('    传导: 测试段报警字触发 → 需要停机复位操作（硬故障，需人工干预）')
                w('    处理: 必须到现场检查机器人4 Unload夹具，确认无卡料后执行停机复位')
            else:
                w(f'    未知错误码 {evt["code"]}，建议查阅设备手册')
            w()

        # ================================================
        # 三、独立报警信号分析
        # ================================================
        w()
        w('━' * 90)
        w('  三、独立报警信号（非ERROR级别）分析')
        w('━' * 90)
        w()

        # 按类型分组
        alarm_groups = defaultdict(list)
        for sig in independent_alarms:
            alarm_groups[sig['description']].append(sig)

        for desc, sigs in alarm_groups.items():
            w(f'  ◆ {desc}（共 {len(sigs)} 次）')
            for sig in sigs:
                w(f'      [{fmt_time(sig["timestamp"])}] 第 {sig["line_no"]} 行')
            w()

        # ================================================
        # 四、全时间线汇总
        # ================================================
        w()
        w('━' * 90)
        w('  四、完整时间线汇总')
        w('━' * 90)
        w()

        all_events = []
        for evt in error_events:
            all_events.append({
                'ts': evt['timestamp'],
                'type': 'ERROR',
                'code': evt['code'],
                'desc': evt['content'][:80],
                'line': evt['line_no'],
            })
        for sig in independent_alarms:
            all_events.append({
                'ts': sig['timestamp'],
                'type': 'ALARM',
                'code': '-',
                'desc': sig['description'],
                'line': sig['line_no'],
            })

        all_events.sort(key=lambda x: x['ts'] if x['ts'] else datetime(2099, 1, 1))

        prev_ts = None
        for evt in all_events:
            gap = ''
            if prev_ts and evt['ts']:
                diff = (evt['ts'] - prev_ts).total_seconds()
                gap = f'(距上一条 {diff:.0f}s)'
            marker = '🔴' if evt['type'] == 'ERROR' else '🟡'
            w(f'  {marker} [{fmt_time(evt["ts"])}] [{evt["type"]}] 错误码:{evt["code"]}  {evt["desc"][:60]}  {gap}')
            prev_ts = evt['ts']

        # ================================================
        # 五、统计汇总
        # ================================================
        w()
        w('━' * 90)
        w('  五、统计汇总')
        w('━' * 90)
        w()
        w(f'  ERROR 事件总数:           {len(error_events)}')
        w(f'  独立报警信号总数:         {len(independent_alarms)}')
        w(f'  总异常事件数:             {len(all_events)}')

        # 按小时分布
        hour_dist = defaultdict(int)
        for evt in all_events:
            if evt['ts']:
                hour_dist[evt['ts'].hour] += 1
        w()
        w('  按小时分布:')
        for h in sorted(hour_dist.keys()):
            bar = '█' * hour_dist[h]
            w(f'    {h:02d}:00 ─ {bar} ({hour_dist[h]}条)')

        # 错误码分布
        code_dist = defaultdict(int)
        for evt in error_events:
            code = evt['code'] or '-'
            code_dist[code] += 1
        w()
        w('  错误码分布:')
        for code, cnt in sorted(code_dist.items(), key=lambda item: str(item[0])):
            w(f'    错误码 {code}: {cnt} 次')

        w()
        w('=' * 90)
        w('   报告结束')
        w('=' * 90)

    print(f'\n✅ 报告已保存到: {output_path}')


# ============================================================
# 主函数
# ============================================================
def main():
    parser = argparse.ArgumentParser(description='PLC报警日志根因分析工具')
    parser.add_argument('--period', type=str, default=None,
                        help='时间表达式，例如 2026-05-20、2026年5月、5月1日到5月5日、周一到周五、最近3天')
    parser.add_argument('--date', type=str, default=None,
                        help='单个日期, 如 2026-05-20')
    parser.add_argument('--start-date', type=str, default=None,
                        help='起始日期, 如 2026-05-01')
    parser.add_argument('--end-date', type=str, default=None,
                        help='结束日期, 如 2026-05-10')
    parser.add_argument('--dates', type=str, default=None,
                        help='多个日期, 逗号分隔, 如 2026-05-01,2026-05-03')
    parser.add_argument('--month', type=str, default=None,
                        help='月份范围, 如 2026年5月 或 5月')
    parser.add_argument('--weekday', type=str, default=None,
                        help='按星期筛选, 如 周一, 周末, 周一到周五')
    parser.add_argument('--output', type=str, default=None,
                        help='输出报告文件名, 默认为 alarm_analysis_report_<range>.md')
    parser.add_argument('--output-dir', type=str, default=None,
                        help='输出报告目录, 若指定则将文件写入该目录')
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

    all_error_events = []
    all_alarm_signals = []
    all_step_events = []
    total_lines = 0

    for source_date, path in source_files:
        print(f'[1/4] 加载日志文件: {path}')
        lines = load_log(path)
        total_lines += len(lines)
        print(f'      共 {len(lines)} 行')

        print('[2/4] 扫描报警事件...')
        error_events, alarm_signals, step_events = scan_log(lines, source_date, path)
        print(f'      ERROR 级别: {len(error_events)} 条')
        print(f'      报警信号:   {len(alarm_signals)} 条')
        print(f'      步序事件:   {len(step_events)} 条')
        all_error_events.extend(error_events)
        all_alarm_signals.extend(alarm_signals)
        all_step_events.extend(step_events)

    print('[3/4] 关联事件与信号...')
    error_events, independent_alarms = correlate_events(all_error_events, all_alarm_signals)
    print(f'      独立报警:   {len(independent_alarms)} 条')

    if args.output:
        output_path = Path(args.output)
    else:
        label = dates[0].strftime('%Y%m%d')
        if len(dates) > 1:
            label = f"{dates[0].strftime('%Y%m%d')}_{dates[-1].strftime('%Y%m%d')}"
        output_path = Path(f'alarm_analysis_report_{label}.md')

    if args.output_dir:
        output_path = Path(args.output_dir) / output_path.name

    if output_path.suffix.lower() != '.md':
        output_path = output_path.with_suffix('.md')

    output_path.parent.mkdir(parents=True, exist_ok=True)

    print('[4/4] 生成 Markdown 报告...')
    generate_markdown_report(error_events, independent_alarms, str(output_path), source_files, total_lines, all_step_events)


if __name__ == '__main__':
    main()
