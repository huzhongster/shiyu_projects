#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PLC 产线日志 — 根因可信度量化输出工具
=======================================
五因子加权模型对根因诊断结论进行可信度打分：
  1. 证据充分度 (30%) — 直接观测到的异常信号/状态变化数量
  2. 因果完整性 (25%) — 从根因到最终故障的传导链路完整度
  3. 历史频率    (20%) — 同类根因在相似工况下的历史出现频率
  4. 时间一致性 (15%) — 根因信号与故障发生的时间对齐程度
  5. 排他性      (10%) — 排除其他根因假设的程度

用法：
  python quantify_root_cause_credibility.py --date 2026-05-20
  python quantify_root_cause_credibility.py --period "2026年5月"
  python quantify_root_cause_credibility.py --date 2026-05-20 --output-dir ./out
"""

import argparse
import json
from pathlib import Path
from datetime import datetime, timedelta, date
from collections import defaultdict
from typing import List, Dict, Optional, Tuple

from common_utils import (
    LOG_ROOT, OUTPUT_ROOT,
    TRACKING_WINDOW_SEC,
    CREDIBILITY_WEIGHTS,
    parse_timestamp, parse_log_level, parse_content,
    detect_alarm, detect_status_changes, detect_step_info,
    extract_error_code, get_effective_timestamp, extract_step_context,
    fmt_time,
    build_date_list, format_date_range,
    get_log_files_for_dates, load_log,
    add_common_cli_args, resolve_output_path, init_logging,
    compute_rolling_stats,
)
from extract_alarm_events import scan_log, trace_consequences, correlate_events


logger = init_logging('quantify_root_cause_credibility')


# ============================================================
# 五因子评分计算
# ============================================================

def score_evidence_sufficiency(event: Dict, consequences: List[Dict]) -> float:
    """
    证据充分度 (30%): 基于状态变化数量 + 报警信号密度。
    评分逻辑：每 1 个状态变化加 0.1，上限 1.0。
    """
    status_changes = [c for c in consequences if c['type'] == 'status_change']
    cascades = [c for c in consequences if c['type'] == 'cascade_alarm']

    count = len(status_changes) + len(cascades)
    score = min(1.0, count * 0.12 + 0.1)
    return round(score, 3)


def score_causal_completeness(consequences: List[Dict], tracking_window_sec: int = TRACKING_WINDOW_SEC) -> float:
    """
    因果完整性 (25%): 评估从根因到故障的传导链完整度。
    评分逻辑：
      - 有 status_change + cascade_alarm → 0.8~1.0
      - 仅有 status_change → 0.4~0.7
      - 仅有 cascade_alarm → 0.3~0.5
      - 无传导 → 0.0~0.2
    """
    status_changes = [c for c in consequences if c['type'] == 'status_change']
    cascades = [c for c in consequences if c['type'] == 'cascade_alarm']

    if status_changes and cascades:
        # 最完整
        ratio = len(cascades) / max(1, len(status_changes))
        return round(min(1.0, 0.7 + ratio * 0.3), 3)
    elif status_changes:
        return round(min(0.7, 0.3 + len(status_changes) * 0.08), 3)
    elif cascades:
        return round(min(0.5, 0.2 + len(cascades) * 0.1), 3)
    else:
        return 0.0


def score_historical_frequency(event: Dict, all_events: List[Dict], all_dates: List[date]) -> float:
    """
    历史频率 (20%): 同类错误码在分析范围内的出现频率。
    评分逻辑：
      - 如果是仅此一次（罕见故障）→ 0.1
      - 如果频繁出现 → 按出现频率线性映射到 0.3~1.0
    """
    event_code = event.get('code', '')
    if not event_code:
        return 0.0

    same_code_events = [e for e in all_events if e.get('code') == event_code]
    occurrence_count = len(same_code_events)

    if occurrence_count == 0:
        return 0.0
    elif occurrence_count == 1:
        return 0.1  # 罕见故障，频率维度打低分（因为可能是偶发）
    else:
        # 映射到 0.3~1.0
        return round(min(1.0, 0.3 + min(occurrence_count, 10) * 0.07), 3)


def score_temporal_alignment(event: Dict, consequences: List[Dict]) -> float:
    """
    时间一致性 (15%): 根因信号与故障发生时间的对齐程度。
    评分逻辑：状态变化越接近故障发生时间，分数越高。
    """
    event_ts = event.get('timestamp')
    if not event_ts:
        return 0.0

    timed_items = [c for c in consequences if c.get('timestamp')]
    if not timed_items:
        return 0.0

    # 计算每个变化与故障时间的间隔
    gaps = []
    for item in timed_items:
        if item['timestamp']:
            delta = abs((item['timestamp'] - event_ts).total_seconds())
            gaps.append(delta)

    if not gaps:
        return 0.0

    avg_gap = sum(gaps) / len(gaps)
    # avg_gap 越小，分数越高（越对齐）
    # 5秒以内 → 1.0，120秒以上 → 0.2
    score = max(0.2, 1.0 - (avg_gap - 5) / 115) if avg_gap > 5 else 1.0
    return round(score, 3)


def score_exclusivity(event: Dict, consequences: List[Dict], all_events: List[Dict]) -> float:
    """
    排他性 (10%): 是否有其他可能的根因解释。
    评分逻辑：
      - 传导链中只有一条清晰的 causal path → 0.8~1.0
      - 存在多个可能的 parallel alarm → 中间值 → 0.3~0.6
    """
    cascades = [c for c in consequences if c['type'] == 'cascade_alarm']
    status_changes = [c for c in consequences if c['type'] == 'status_change']

    # 如果有其他 ERROR 同时发生，降低排他性
    event_ts = event.get('timestamp')
    if event_ts:
        nearby_errors = sum(
            1 for e in all_events
            if e.get('timestamp') and e != event and
            abs((e['timestamp'] - event_ts).total_seconds()) <= 30
        )
    else:
        nearby_errors = 0

    # 简洁的传导路径 → 高排他性
    if len(cascades) + len(status_changes) <= 1:
        base = 0.9
    elif len(cascades) + len(status_changes) <= 3:
        base = 0.7
    else:
        base = 0.5

    # 减少附近并发错误的惩罚
    score = base - (nearby_errors * 0.15)
    return round(max(0.1, score), 3)


# ============================================================
# 综合评分
# ============================================================
def compute_credibility(
    event: Dict,
    consequences: List[Dict],
    all_events: List[Dict],
    all_dates: List[date],
    weights: Dict[str, float] = CREDIBILITY_WEIGHTS,
) -> Dict:
    """
    计算综合可信度评分。
    """
    factors = {
        '证据充分度': {
            'weight': weights.get('evidence_sufficiency', 0.30),
            'raw_score': score_evidence_sufficiency(event, consequences),
        },
        '因果完整性': {
            'weight': weights.get('causal_completeness', 0.25),
            'raw_score': score_causal_completeness(consequences),
        },
        '历史频率': {
            'weight': weights.get('historical_frequency', 0.20),
            'raw_score': score_historical_frequency(event, all_events, all_dates),
        },
        '时间一致性': {
            'weight': weights.get('temporal_alignment', 0.15),
            'raw_score': score_temporal_alignment(event, consequences),
        },
        '排他性': {
            'weight': weights.get('exclusivity', 0.10),
            'raw_score': score_exclusivity(event, consequences, all_events),
        },
    }

    # 计算加权总分
    weighted_sum = 0.0
    total_weight = 0.0
    for name, fdata in factors.items():
        w = fdata['weight']
        r = fdata['raw_score']
        fdata['weighted_score'] = round(w * r, 3)
        weighted_sum += w * r
        total_weight += w

    total_score = round(weighted_sum / total_weight, 3) if total_weight > 0 else 0.0

    # 可信度等级
    if total_score >= 0.80:
        level = 'A — 高可信度'
        level_icon = '🟢'
    elif total_score >= 0.50:
        level = 'B — 中等可信度'
        level_icon = '🟡'
    elif total_score >= 0.30:
        level = 'C — 低可信度'
        level_icon = '🟠'
    else:
        level = 'D — 极低可信度'
        level_icon = '🔴'

    return {
        'total_score': total_score,
        'confidence_level': level,
        'confidence_icon': level_icon,
        'factors': factors,
    }


# ============================================================
# 主分析函数
# ============================================================
def analyze_credibility(
    lines: List[str],
    source_date: date,
    source_file: Path,
    all_dates: List[date],
) -> List[Dict]:
    """
    对日志中的所有错误事件进行可信度量化评估。
    """
    error_events, alarm_signals, step_events = scan_log(lines, source_date, source_file)
    correlated_errors, _ = correlate_events(error_events, alarm_signals)

    results = []
    for evt in correlated_errors:
        event_idx = evt['line_no'] - 1
        consequences = trace_consequences(lines, event_idx, evt['timestamp'], TRACKING_WINDOW_SEC)
        credibility = compute_credibility(evt, consequences, correlated_errors, all_dates)
        results.append({
            'event': evt,
            'consequences': consequences[:15],
            'credibility': credibility,
        })

    return results


# ============================================================
# Markdown 报告生成
# ============================================================
def generate_markdown_report(
    results: List[Dict],
    output_path: str,
    source_files: List[Tuple[date, Path]],
    total_lines: int,
):
    """生成根因可信度量化 Markdown 报告"""
    lines = []
    lines.append('# PLC 产线 — 根因可信度量化评估报告')
    lines.append('')
    lines.append('## 报告元信息')
    lines.append('')
    date_range_str = format_date_range([d for d, _ in source_files])
    lines.append(f'- 分析日期: {date_range_str}')
    lines.append(f'- 日志文件数: {len(source_files)}')
    lines.append(f'- 总日志行数: {total_lines}')
    lines.append(f'- 生成时间: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}')
    lines.append('')

    # 一、评分模型说明
    lines.append('## 一、五因子加权评分模型')
    lines.append('')
    lines.append('| 因子 | 权重 | 评估维度 | 评分逻辑 |')
    lines.append('|------|------|----------|----------|')
    lines.append('| 证据充分度 | 30% | 直接观测到的异常信号/状态变化数量 | 每个状态变化 +0.12 |')
    lines.append('| 因果完整性 | 25% | 从根因到最终故障的传导链路完整度 | 有状态+告警传导 → 高分 |')
    lines.append('| 历史频率 | 20% | 同类根因的历史出现频率 | 频率越高越可信 |')
    lines.append('| 时间一致性 | 15% | 根因信号与故障时间的对齐 | 信号越接近故障时间越高 |')
    lines.append('| 排他性 | 10% | 排除其他根因假设的程度 | 单一因果链 → 高分 |')
    lines.append('')

    lines.append('### 可信度等级划分')
    lines.append('')
    lines.append('| 等级 | 分数范围 | 含义 |')
    lines.append('|------|----------|------|')
    lines.append('| 🟢 A — 高可信度 | ≥ 0.80 | 根因诊断结论有充分证据，可直接用于决策 |')
    lines.append('| 🟡 B — 中等可信度 | 0.50 ~ 0.79 | 根因方向明确，但部分证据需要补充 |')
    lines.append('| 🟠 C — 低可信度 | 0.30 ~ 0.49 | 根因不明确，建议结合现场检查确认 |')
    lines.append('| 🔴 D — 极低可信度 | < 0.30 | 证据不足，需要重新采集数据或人工分析 |')
    lines.append('')

    # 二、评估总览
    lines.append('## 二、可信度评估总览')
    lines.append('')

    level_counts = defaultdict(int)
    for r in results:
        level_counts[r['credibility']['confidence_level']] += 1
    avg_score = sum(r['credibility']['total_score'] for r in results) / max(1, len(results))

    lines.append(f'| 指标 | 数值 |')
    lines.append(f'|------|------|')
    lines.append(f'| 评估事件数 | {len(results)} |')
    lines.append(f'| 平均可信度 | {avg_score:.1%} |')
    for level_name in ['A — 高可信度', 'B — 中等可信度', 'C — 低可信度', 'D — 极低可信度']:
        cnt = level_counts.get(level_name, 0)
        icon = '🟢' if 'A' in level_name else '🟡' if 'B' in level_name else '🟠' if 'C' in level_name else '🔴'
        bar = '█' * cnt
        lines.append(f'| {icon} {level_name} | {cnt} {bar} |')
    lines.append('')

    # 三、逐事件详细评估
    lines.append('## 三、逐事件可信度详细评估')
    lines.append('')

    for i, item in enumerate(results, 1):
        evt = item['event']
        cred = item['credibility']
        icon = cred['confidence_icon']
        level = cred['confidence_level']

        lines.append(f'### 事件 #{i} — {icon} {level}')
        lines.append('')
        lines.append(f'- **时间**: {fmt_time(evt.get("timestamp"))}')
        lines.append(f'- **错误码**: {evt.get("code", "-")}')
        lines.append(f'- **内容**: {evt.get("content", "")[:100]}')
        lines.append(f'- **综合评分**: **{cred["total_score"]:.1%}**')
        lines.append('')

        # 各因子评分表
        lines.append('| 因子 | 权重 | 原始得分 | 加权分 | 得分条 |')
        lines.append('|------|------|----------|--------|--------|')

        factors_sorted = sorted(
            cred['factors'].items(),
            key=lambda x: x[1]['raw_score'],
            reverse=True
        )

        for name, fdata in factors_sorted:
            w = fdata['weight']
            raw = fdata['raw_score']
            wscore = fdata.get('weighted_score', w * raw)
            bar = '█' * int(raw * 20) + '░' * (20 - int(raw * 20))
            lines.append(f'| {name} | {w:.0%} | {raw:.3f} | {wscore:.3f} | {bar} |')

        lines.append('')

        # 简要分析
        weakest = min(factors_sorted, key=lambda x: x[1]['raw_score'])
        strongest = max(factors_sorted, key=lambda x: x[1]['raw_score'])

        lines.append(f'> 💡 **分析**: 最强因子为 **{strongest[0]}** ({strongest[1]["raw_score"]:.1%})，'
                     f'最弱因子为 **{weakest[0]}** ({weakest[1]["raw_score"]:.1%})。')
        if cred['total_score'] < 0.50:
            lines.append(f'> ⚠️ 建议重点补充 **{weakest[0]}** 的证据以提高诊断可信度。')
        lines.append('')

    # 四、总结
    lines.append('## 四、评估总结')
    lines.append('')
    high_conf = level_counts.get('A — 高可信度', 0)
    mid_conf = level_counts.get('B — 中等可信度', 0)
    low_conf = level_counts.get('C — 低可信度', 0) + level_counts.get('D — 极低可信度', 0)

    lines.append(f'- ✅ **高可信度事件**: {high_conf} 个 — 可直接用于根因决策')
    lines.append(f'- ⚡ **中等可信度事件**: {mid_conf} 个 — 建议补充现场验证')
    lines.append(f'- ⚠️ **低可信度事件**: {low_conf} 个 — 需要人工介入分析')
    lines.append(f'- 📊 **整体平均可信度**: {avg_score:.1%}')
    lines.append('')

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    print(f'\n✅ Markdown 报告已保存到: {output_path}')

    # 同时保存 JSON
    json_path = str(output_path).replace('.md', '.json')
    json_data = []
    for item in results:
        evt = item['event']
        cred = item['credibility']
        json_data.append({
            'event': {
                'timestamp': fmt_time(evt.get('timestamp')),
                'code': evt.get('code', ''),
                'content': evt.get('content', '')[:100],
            },
            'credibility': {
                'total_score': cred['total_score'],
                'level': cred['confidence_level'],
                'factors': {
                    name: {
                        'weight': fdata['weight'],
                        'raw_score': fdata['raw_score'],
                        'weighted_score': fdata['weighted_score'],
                    }
                    for name, fdata in cred['factors'].items()
                },
            },
        })

    with open(json_path, 'w', encoding='utf-8') as f:
        json.dump(json_data, f, ensure_ascii=False, indent=2)
    print(f'✅ JSON 数据已保存到: {json_path}')


# ============================================================
# 主函数
# ============================================================
def main():
    parser = argparse.ArgumentParser(description='PLC 产线根因可信度量化评估工具')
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

    all_results = []
    total_lines = 0

    for source_date, path in source_files:
        print(f'[加载] 日志文件: {path}')
        lines_data = load_log(str(path))
        total_lines += len(lines_data)
        print(f'       共 {len(lines_data)} 行')

        print(f'[分析] 根因可信度量化评估...')
        day_results = analyze_credibility(lines_data, source_date, path, dates)
        all_results.extend(day_results)

    output_path = resolve_output_path(args, dates, '_credibility')
    generate_markdown_report(all_results, str(output_path), source_files, total_lines)


if __name__ == '__main__':
    main()
