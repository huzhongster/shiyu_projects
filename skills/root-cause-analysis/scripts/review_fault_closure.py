#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PLC 产线日志 — 失效闭环复盘工具
=================================
支持预测与实际的对比、记录全生命周期时间线、更新经验库。

用法：
  # 复盘模式：提供预测 JSON + 实际根因，生成闭环报告
  python review_fault_closure.py \
      --prediction-json /path/to/prediction.json \
      --actual-root-cause "传感器A信号线松动" \
      --resolution-time "2026-05-20 14:30:00" \
      --feedback-notes "更换传感器信号线后恢复"

  # 批量复盘模式：分析日志中的故障并生成复盘基线
  python review_fault_closure.py --date 2026-05-20
  python review_fault_closure.py --period "2026年5月"
"""

import argparse
import json
from pathlib import Path
from datetime import datetime, timedelta, date
from collections import defaultdict
from typing import List, Dict, Optional, Tuple

from common_utils import (
    LOG_ROOT, OUTPUT_ROOT, DATA_ROOT,
    parse_timestamp,
    fmt_time,
    build_date_list, format_date_range,
    get_log_files_for_dates, load_log,
    add_common_cli_args, resolve_output_path, init_logging,
)
from extract_alarm_events import scan_log, correlate_events, trace_consequences


logger = init_logging('review_fault_closure')

# 故障案例索引路径
FAULT_CASE_INDEX_PATH = Path(DATA_ROOT) / 'fault_case_index.json'


# ============================================================
# 闭环复盘核心
# ============================================================

def compute_accuracy(prediction: Dict, actual_root_cause: str) -> Dict:
    """
    计算预测准确度。
    """
    pred_cause = prediction.get('root_cause', '')
    pred_layer = prediction.get('primary_layer', '')

    # 词级匹配
    pred_keywords = set(pred_cause.lower().split())
    actual_keywords = set(actual_root_cause.lower().split())

    if not actual_keywords:
        return {'match_type': '空输入', 'accuracy': 0.0}

    common = pred_keywords & actual_keywords
    jaccard = len(common) / len(pred_keywords | actual_keywords) if (pred_keywords | actual_keywords) else 0

    # 判断匹配等级
    if pred_cause.lower().strip() == actual_root_cause.lower().strip():
        match_type = '完全匹配'
        accuracy = 1.0
    elif jaccard >= 0.7:
        match_type = '高度相似'
        accuracy = 0.85
    elif jaccard >= 0.4:
        match_type = '部分匹配'
        accuracy = 0.5
    elif jaccard >= 0.2:
        match_type = '低度匹配'
        accuracy = 0.3
    else:
        match_type = '不匹配'
        accuracy = 0.0

    return {
        'match_type': match_type,
        'accuracy': accuracy,
        'jaccard_similarity': round(jaccard, 3),
        'predicted_root_cause': pred_cause,
        'actual_root_cause': actual_root_cause,
        'predicted_layer': pred_layer,
    }


def build_lifecycle_timeline(
    event: Dict,
    consequences: List[Dict],
    resolution_time: Optional[datetime] = None,
    feedback_notes: str = '',
) -> List[Dict]:
    """
    构建故障全生命周期时间线。
    """
    timeline = []

    # T0: 故障首次出现
    if event.get('timestamp'):
        timeline.append({
            'phase': '故障发生',
            'timestamp': event['timestamp'],
            'description': f'ERROR {event.get("code", "")}: {event.get("content", "")[:60]}',
        })

    # T1: 状态变化
    for c in consequences:
        if c['type'] == 'status_change' and c.get('timestamp'):
            timeline.append({
                'phase': '状态传导',
                'timestamp': c['timestamp'],
                'description': f'{c["status"]} → {c["value"]}',
            })

    # T2: 连锁报警
    for c in consequences:
        if c['type'] == 'cascade_alarm' and c.get('timestamp'):
            timeline.append({
                'phase': '连锁告警',
                'timestamp': c['timestamp'],
                'description': c.get('description', ''),
            })

    # T3: 响应处理
    if resolution_time:
        timeline.append({
            'phase': '故障处理',
            'timestamp': resolution_time,
            'description': feedback_notes[:100] if feedback_notes else '已记录处理结果',
        })

    # 按时间排序
    timeline.sort(key=lambda x: x['timestamp'] if x['timestamp'] else datetime(2099, 1, 1))

    return timeline


def load_fault_index() -> Dict:
    """加载故障案例索引"""
    if not FAULT_CASE_INDEX_PATH.exists():
        return {'cases': []}
    try:
        with open(FAULT_CASE_INDEX_PATH, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        logger.warning(f'加载故障索引失败: {e}')
        return {'cases': []}


def update_fault_index(
    event: Dict,
    accuracy_result: Dict,
    resolution_time: Optional[datetime],
    feedback_notes: str,
):
    """
    将复盘结果追加到故障案例索引中。
    """
    index = load_fault_index()
    cases = index.get('cases', [])

    # 生成新案例ID
    existing_ids = [c.get('case_id', '') for c in cases]
    max_id = 0
    for cid in existing_ids:
        if cid.startswith('CASE-'):
            try:
                num = int(cid[5:])
                max_id = max(max_id, num)
            except ValueError:
                pass

    new_case = {
        'case_id': f'CASE-{max_id + 1:04d}',
        'source_file': '闭环复盘',
        'report_date': date.today().isoformat(),
        'error_codes': [event.get('code', '')] if event.get('code') else [],
        'timestamp': fmt_time(event.get('timestamp')) if event.get('timestamp') else '',
        'summary': (
            f'[复盘] 预测: {accuracy_result.get("predicted_root_cause", "")[:40]} '
            f'→ 实际: {accuracy_result.get("actual_root_cause", "")[:40]} '
            f'(准确度: {accuracy_result.get("accuracy", 0):.0%})'
        ),
        'steps': [],
        'station': '',
        'keywords': [],
        'closure_info': {
            'accuracy': accuracy_result.get('accuracy', 0),
            'match_type': accuracy_result.get('match_type', ''),
            'resolution_time': fmt_time(resolution_time) if resolution_time else '',
            'feedback_notes': feedback_notes[:200],
            'review_date': date.today().isoformat(),
        },
    }

    cases.append(new_case)
    index['cases'] = cases
    index['case_count'] = len(cases)
    index['last_updated'] = datetime.now().isoformat()

    FAULT_CASE_INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
    FAULT_CASE_INDEX_PATH.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'✅ 已更新故障案例索引: {new_case["case_id"]} → {FAULT_CASE_INDEX_PATH}')


# ============================================================
# 主分析函数
# ============================================================
def analyze_baseline_closure(
    lines: List[str],
    source_date: date,
    source_file: Path,
) -> List[Dict]:
    """
    从日志中提取故障基线用于复盘（无预测对比时）。
    """
    error_events, alarm_signals, step_events = scan_log(lines, source_date, source_file)
    correlated_errors, _ = correlate_events(error_events, alarm_signals)

    baselines = []
    for evt in correlated_errors:
        event_idx = evt['line_no'] - 1
        consequences = trace_consequences(lines, event_idx, evt['timestamp'], 120)

        timeline = build_lifecycle_timeline(evt, consequences)

        baselines.append({
            'event': evt,
            'timeline': timeline,
            'consequences': consequences,
            'total_duration_sec': (
                (timeline[-1]['timestamp'] - timeline[0]['timestamp']).total_seconds()
                if len(timeline) >= 2 and timeline[0]['timestamp'] and timeline[-1]['timestamp']
                else 0
            ),
        })

    return baselines


def run_closure_review(
    prediction_path: Optional[str],
    actual_root_cause: Optional[str],
    resolution_time_str: Optional[str],
    feedback_notes: str,
    source_date: date,
    source_file: Path,
) -> Dict:
    """
    执行闭环复盘：对比预测与实际，生成生命周期时间线。
    """
    # 加载预测 JSON
    prediction = {}
    if prediction_path:
        try:
            with open(prediction_path, 'r', encoding='utf-8') as f:
                prediction_data = json.load(f)
                # 支持单条或多条预测
                if isinstance(prediction_data, list):
                    prediction = prediction_data[0] if prediction_data else {}
                else:
                    prediction = prediction_data
        except Exception as e:
            print(f'[WARN] 无法加载预测 JSON: {e}')
            prediction = {}

    # 计算准确度
    accuracy_result = compute_accuracy(prediction, actual_root_cause or '')

    # 解析处置时间
    resolution_time = None
    if resolution_time_str:
        resolution_time = parse_timestamp(resolution_time_str)

    # 从预测中提取事件信息构建时间线
    event = {
        'code': prediction.get('error_code', ''),
        'content': prediction.get('event_description', prediction.get('summary', '')),
        'timestamp': parse_timestamp(prediction.get('timestamp', '')),
        'line_no': 0,
    }

    # 构建时间线
    consequences = prediction.get('consequences', [])
    timeline = build_lifecycle_timeline(
        event,
        [{'type': c.get('type', 'status_change'), 'timestamp': parse_timestamp(c.get('timestamp', '')),
          'status': c.get('status', ''), 'value': c.get('value', ''), 'description': c.get('description', '')}
         for c in consequences],
        resolution_time,
        feedback_notes,
    )

    # 更新故障案例索引
    if actual_root_cause:
        update_fault_index(event, accuracy_result, resolution_time, feedback_notes)

    return {
        'accuracy': accuracy_result,
        'timeline': timeline,
        'event': event,
    }


# ============================================================
# Markdown 报告生成
# ============================================================
def generate_baseline_markdown_report(
    baselines: List[Dict],
    output_path: str,
    source_files: List[Tuple[date, Path]],
    total_lines: int,
):
    """生成批量复盘基线 Markdown 报告"""
    lines = []
    lines.append('# PLC 产线 — 失效闭环复盘报告（基线模式）')
    lines.append('')
    lines.append('## 报告元信息')
    lines.append('')
    date_range_str = format_date_range([d for d, _ in source_files])
    lines.append(f'- 分析日期: {date_range_str}')
    lines.append(f'- 日志文件数: {len(source_files)}')
    lines.append(f'- 总日志行数: {total_lines}')
    lines.append(f'- 生成时间: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}')
    lines.append(f'- 模式: 基线（无预测对比）')
    lines.append('')

    lines.append('## 一、故障全生命周期时间线')
    lines.append('')

    for i, bl in enumerate(baselines, 1):
        evt = bl['event']
        lines.append(f'### 事件 #{i} — ERROR {evt.get("code", "-")}')
        lines.append('')
        lines.append(f'- **时间**: {fmt_time(evt.get("timestamp"))}')
        lines.append(f'- **内容**: {evt.get("content", "")[:80]}')
        lines.append(f'- **全生命周期时长**: {bl["total_duration_sec"]:.0f}s')
        lines.append('')

        timeline = bl['timeline']
        if timeline:
            lines.append('| 阶段 | 时间 | 描述 |')
            lines.append('|------|------|------|')
            for item in timeline:
                icon = '🔴' if '发生' in item['phase'] else '🟡' if '传导' in item['phase'] else '🟠' if '告警' in item['phase'] else '🟢'
                lines.append(
                    f'| {icon} {item["phase"]} | {fmt_time(item["timestamp"])} | {item["description"][:60]} |'
                )
            lines.append('')
        else:
            lines.append('> 无时间线数据')
            lines.append('')

        # 复盘检查项
        lines.append('**🎯 复盘检查项**:')
        lines.append(f'- [ ] 确认根因: ______')
        lines.append(f'- [ ] 处置措施: ______')
        lines.append(f'- [ ] 处置时间: ______')
        lines.append(f'- [ ] 是否闭环: ______')
        lines.append(f'- [ ] 经验沉淀: ______')
        lines.append('')

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    print(f'\n✅ Markdown 报告已保存到: {output_path}')


def generate_closure_markdown_report(
    review_result: Dict,
    output_path: str,
):
    """生成单次闭环复盘 Markdown 报告"""
    accuracy = review_result['accuracy']
    timeline = review_result['timeline']

    lines = []
    lines.append('# PLC 产线 — 失效闭环复盘报告')
    lines.append('')
    lines.append('## 一、复盘信息')
    lines.append('')
    lines.append(f'- 复盘时间: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}')
    lines.append(f'- 复盘模式: 预测 vs 实际')
    lines.append('')

    # 预测 vs 实际对比
    lines.append('## 二、预测 vs 实际对比')
    lines.append('')
    lines.append('| 项目 | 预测结果 | 实际情况 |')
    lines.append('|------|----------|----------|')
    lines.append(f'| 根因 | {accuracy.get("predicted_root_cause", "—")[:50]} | {accuracy.get("actual_root_cause", "—")[:50]} |')
    lines.append(f'| 根因层 | {accuracy.get("predicted_layer", "—")} | - |')
    lines.append(f'| 匹配等级 | - | {accuracy.get("match_type", "—")} |')
    lines.append(f'| Jaccard 相似度 | - | {accuracy.get("jaccard_similarity", 0):.1%} |')
    lines.append(f'| 准确度 | - | **{accuracy.get("accuracy", 0):.0%}** |')
    lines.append('')

    # 准确度仪表盘
    acc = accuracy.get('accuracy', 0)
    filled = '█' * int(acc * 20)
    empty = '░' * (20 - int(acc * 20))
    icon = '🟢' if acc >= 0.8 else '🟡' if acc >= 0.5 else '🟠' if acc >= 0.3 else '🔴'
    lines.append(f'### 准确度: {icon} {acc:.0%}')
    lines.append(f'')
    lines.append(f'```')
    lines.append(f'{filled}{empty} {acc:.0%}')
    lines.append(f'```')
    lines.append('')

    # 全生命周期时间线
    lines.append('## 三、故障全生命周期时间线')
    lines.append('')

    if timeline:
        lines.append('```mermaid')
        lines.append('timeline')
        lines.append('    title 故障全生命周期')
        for item in timeline:
            ts = fmt_time(item['timestamp'])
            desc = item['description'][:40]
            lines.append(f'    {item["phase"]} : {ts} : {desc}')
        lines.append('```')
        lines.append('')

        lines.append('| 阶段 | 时间 | 描述 |')
        lines.append('|------|------|------|')
        for item in timeline:
            icon = '🔴' if '发生' in item['phase'] else '🟡' if '传导' in item['phase'] else '🟠' if '告警' in item['phase'] else '🟢'
            lines.append(
                f'| {icon} {item["phase"]} | {fmt_time(item["timestamp"])} | {item["description"][:60]} |'
            )
        lines.append('')
    else:
        lines.append('> 无时间线数据')
        lines.append('')

    # 分析与改进
    lines.append('## 四、复盘分析与改进')
    lines.append('')

    if acc >= 0.80:
        lines.append('✅ **诊断准确度高** — 预测模型在该场景下表现优秀。')
        lines.append('')
        lines.append('- 建议: 将此案例作为正样本加入训练集。')
    elif acc >= 0.50:
        lines.append('⚡ **诊断部分准确** — 根因方向正确但细节有误差。')
        lines.append('')
        lines.append('- 建议: 补充实际根因描述，优化关键词匹配。')
    elif acc > 0:
        lines.append('⚠️ **诊断不准确** — 预测与实际根因差异较大。')
        lines.append('')
        lines.append('- 建议: 深入分析误差原因，考虑新增特征/标签。')
    else:
        lines.append('🔴 **无法评估** — 预测与实际根因差异巨大或输入不完整。')
        lines.append('')
        lines.append('- 建议: 重新审查预测模型的输入数据。')

    lines.append('')

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    print(f'\n✅ Markdown 报告已保存到: {output_path}')


# ============================================================
# 主函数
# ============================================================
def main():
    parser = argparse.ArgumentParser(description='PLC 产线失效闭环复盘工具')
    parser.add_argument('--prediction-json', type=str, default=None,
                        help='预测结果 JSON 文件路径')
    parser.add_argument('--actual-root-cause', type=str, default=None,
                        help='实际根因描述')
    parser.add_argument('--resolution-time', type=str, default=None,
                        help='故障处置时间 (YYYY-MM-DD HH:MM:SS)')
    parser.add_argument('--feedback-notes', type=str, default='',
                        help='故障反馈说明')
    add_common_cli_args(parser)
    args = parser.parse_args()

    # 判断模式
    is_closure_mode = bool(args.prediction_json or args.actual_root_cause)

    if is_closure_mode:
        # 闭环复盘模式（单次对比）
        print('[复盘] 闭环复盘模式')
        if not args.prediction_json:
            print('[WARN] 未提供 --prediction-json，将仅记录实际根因。')

        if not args.date and not args.period:
            args.date = date.today().isoformat()

        dates = build_date_list(args) if (args.date or args.period) else [date.today()]
        source_files = get_log_files_for_dates(dates) if dates else []
        source_date = dates[0] if dates else date.today()
        source_file = source_files[0][1] if source_files else Path('.')

        review_result = run_closure_review(
            args.prediction_json,
            args.actual_root_cause,
            args.resolution_time,
            args.feedback_notes,
            source_date,
            source_file,
        )

        output_path = resolve_output_path(args, dates, '_closure')
        generate_closure_markdown_report(review_result, str(output_path))

    else:
        # 批量基线模式
        print('[基线] 批量复盘基线模式')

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

        all_baselines = []
        total_lines = 0

        for source_date, path in source_files:
            print(f'[加载] 日志文件: {path}')
            lines_data = load_log(str(path))
            total_lines += len(lines_data)
            print(f'       共 {len(lines_data)} 行')

            print(f'[分析] 故障全生命周期时间线...')
            baselines = analyze_baseline_closure(lines_data, source_date, path)
            all_baselines.extend(baselines)

        output_path = resolve_output_path(args, dates, '_closure')
        generate_baseline_markdown_report(all_baselines, str(output_path), source_files, total_lines)


if __name__ == '__main__':
    main()
