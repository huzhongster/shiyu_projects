#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PLC 产线日志 — 历史故障相似匹配工具
=====================================
四层匹配模型找到历史上最相似的失效案例：
  1. L1 精确错误码匹配 — 错误码完全相同
  2. L2 Jaccard 文本相似度 > 0.6 — 基于关键词集合
  3. L3 状态序列片段编辑距离 — DTW/编辑距离
  4. L4 工站 + 步序上下文 — 生产环境相似度

用法：
  # 先构建索引（首次使用）
  python match_historical_faults.py --build-index

  # 匹配当前故障与历史案例
  python match_historical_faults.py --date 2026-05-20
  python match_historical_faults.py --period "2026年5月"
"""

import argparse
import json
import re
from pathlib import Path
from datetime import datetime, timedelta, date
from collections import defaultdict
from typing import List, Dict, Optional, Tuple, Set

from common_utils import (
    LOG_ROOT, OUTPUT_ROOT, DATA_ROOT,
    CONTEXT_LINES, JACCARD_SIMILARITY_THRESHOLD,
    parse_timestamp, parse_log_level, parse_content,
    detect_alarm, detect_status_changes, detect_step_info,
    extract_error_code, get_effective_timestamp, extract_step_context,
    fmt_time,
    build_date_list, format_date_range,
    get_log_files_for_dates, load_log,
    add_common_cli_args, resolve_output_path, init_logging,
    compute_jaccard_similarity,
)
from extract_alarm_events import scan_log, trace_consequences, correlate_events

logger = init_logging('match_historical_faults')

# 索引文件路径
FAULT_CASE_INDEX_PATH = Path(DATA_ROOT) / 'fault_case_index.json'


# ============================================================
# 索引构建模式
# ============================================================
def extract_keywords_from_text(text: str) -> Set[str]:
    """从文本中提取关键词集合（中文按2字符窗口分词 + 英文按空格）"""
    keywords = set()
    # 提取英文单词/缩写
    eng_tokens = re.findall(r'[A-Za-z_]{2,}', text)
    keywords.update(t.lower() for t in eng_tokens)

    # 提取中文2-gram
    cleaned = re.sub(r'[^\u4e00-\u9fff]', '', text)
    for i in range(len(cleaned) - 1):
        keywords.add(cleaned[i:i+2])

    # 提取数字/编号
    num_tokens = re.findall(r'\d{2,}', text)
    keywords.update(num_tokens)

    return keywords


def build_fault_index() -> Dict:
    """
    扫描 data/ 目录下的 alarm_analysis_final_summary_*.md 文件，
    提取所有历史故障案例并构建索引。
    """
    print('[索引构建] 开始扫描历史故障总结报告...')

    data_dir = Path(DATA_ROOT)
    if not data_dir.exists():
        print(f'[ERROR] 数据目录不存在: {data_dir}')
        return {}

    report_files = sorted(data_dir.glob('alarm_analysis_final_summary_*.md'))
    if not report_files:
        print(f'[WARN] 未找到 alarm_analysis_final_summary_*.md 文件')
        return {}

    cases = []
    case_id = 1

    for report_path in report_files:
        print(f'[解析] {report_path.name}')
        content = report_path.read_text(encoding='utf-8', errors='replace')

        # 提取日期信息
        date_match = re.search(r'alarm_analysis_final_summary_(\d{4}-\d{2}-\d{2})', str(report_path.name))
        report_date = date_match.group(1) if date_match else 'unknown'

        # 按分隔线切分事件
        sections = re.split(r'\n---\n|## |### ', content)

        for section in sections:
            if not section.strip():
                continue
            if len(section) < 50:
                continue

            # 提取错误码
            error_codes = set(re.findall(r'错误码[：:]\s*(\S+)', section))
            error_codes |= set(re.findall(r'ERROR[\s_]?(\d+)', section, re.IGNORECASE))
            error_codes |= set(re.findall(r'Err[_\s]?(\d+)', section))
            code_list = sorted(error_codes)

            # 提取时间戳
            ts_match = re.search(r'(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})|(\d{2}:\d{2}:\d{2})', section)
            timestamp = ts_match.group(0) if ts_match else f'{report_date} 00:00:00'

            # 提取内容摘要
            summary = section[:200].strip().replace('\n', ' ')

            # 提取步序号
            step_matches = re.findall(r'步序[：:]\s*(\d+)', section)
            step_matches += re.findall(r'[Ss]tep[_\s](\d+)', section)

            # 提取工站
            station_match = re.search(r'(工[站位]\d+|S\s?\d+|站\d+)', section)

            # 关键词
            keywords = extract_keywords_from_text(section)
            keyword_list = sorted(keywords)[:50]  # 限制数量

            case = {
                'case_id': f'CASE-{case_id:04d}',
                'source_file': report_path.name,
                'report_date': report_date,
                'error_codes': code_list,
                'timestamp': timestamp,
                'summary': summary,
                'steps': sorted(set(step_matches)),
                'station': station_match.group(0) if station_match else '',
                'keywords': keyword_list,
            }
            cases.append(case)
            case_id += 1

    # 构建 JSON 索引
    index = {
        'build_time': datetime.now().isoformat(),
        'source_count': len(report_files),
        'case_count': len(cases),
        'cases': cases,
    }

    FAULT_CASE_INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
    FAULT_CASE_INDEX_PATH.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'\n✅ 索引构建完成: {len(cases)} 条案例 → {FAULT_CASE_INDEX_PATH}')
    print(f'   来源报告: {len(report_files)} 个')

    return index


# ============================================================
# 分层匹配
# ============================================================
def match_by_error_code(event: Dict, cases: List[Dict]) -> List[Tuple[Dict, float]]:
    """L1: 精确错误码匹配"""
    results = []
    event_code = event.get('code', '')
    if not event_code:
        return results

    for case in cases:
        if event_code in case.get('error_codes', []):
            results.append((case, 1.0))
    return results


def match_by_jaccard(event: Dict, cases: List[Dict], threshold: float = JACCARD_SIMILARITY_THRESHOLD) -> List[Tuple[Dict, float]]:
    """L2: Jaccard 文本相似度匹配"""
    results = []
    event_content = event.get('content', '')
    event_keywords = extract_keywords_from_text(event_content)

    if not event_keywords:
        return results

    for case in cases:
        case_keywords = set(case.get('keywords', []))
        if not case_keywords:
            continue
        sim = compute_jaccard_similarity(event_keywords, case_keywords)
        if sim >= threshold:
            results.append((case, round(sim, 3)))
    return results


def match_by_step_sequence(event: Dict, cases: List[Dict]) -> List[Tuple[Dict, float]]:
    """L3: 步序序列匹配（基于步序集合的 Jaccard）"""
    results = []
    event_steps = set()
    # 从事件内容中提取步序
    event_content = event.get('content', '')
    step_matches = re.findall(r'步序[：:]\s*(\d+)', event_content)
    step_matches += re.findall(r'[Ss]tep[_\s](\d+)', event_content)
    event_steps = set(step_matches)

    if not event_steps:
        return results

    for case in cases:
        case_steps = set(case.get('steps', []))
        if not case_steps:
            continue
        intersection = event_steps & case_steps
        union = event_steps | case_steps
        sim = len(intersection) / len(union) if union else 0
        if sim > 0:
            results.append((case, round(sim, 3)))
    return results


def match_by_station_context(event: Dict, cases: List[Dict]) -> List[Tuple[Dict, float]]:
    """L4: 工站 + 步序上下文匹配"""
    results = []
    event_content = event.get('content', '')
    # 提取工站
    station_match = re.search(r'(工[站位]\d+|S\s?\d+|站\d+)', event_content)
    event_station = station_match.group(0) if station_match else ''

    for case in cases:
        score = 0.0
        case_station = case.get('station', '')

        # 工站匹配
        if event_station and case_station and event_station == case_station:
            score += 0.5

        # 上下文关键词匹配
        event_keywords = extract_keywords_from_text(event_content)
        case_keywords = set(case.get('keywords', []))
        if event_keywords and case_keywords:
            common = event_keywords & case_keywords
            if event_keywords:
                kw_sim = len(common) / len(event_keywords)
                score += kw_sim * 0.5

        if score > 0.1:
            results.append((case, round(score, 3)))
    return results


# ============================================================
# 综合匹配
# ============================================================
def find_matches(
    event: Dict,
    cases: List[Dict],
    top_k: int = 5,
) -> Dict:
    """
    四层综合匹配，返回分层匹配结果和综合排序。
    """
    l1_results = match_by_error_code(event, cases)
    l2_results = match_by_jaccard(event, cases)
    l3_results = match_by_step_sequence(event, cases)
    l4_results = match_by_station_context(event, cases)

    # 综合评分（去重 + 加权）
    combined_scores = defaultdict(float)
    layer_hits = defaultdict(set)

    for case, score in l1_results:
        combined_scores[case['case_id']] += score * 1.0  # 精确匹配权重最高
        layer_hits['L1_错误码匹配'].add(case['case_id'])

    for case, score in l2_results:
        combined_scores[case['case_id']] += score * 0.7
        layer_hits['L2_文本相似度'].add(case['case_id'])

    for case, score in l3_results:
        combined_scores[case['case_id']] += score * 0.5
        layer_hits['L3_步序序列'].add(case['case_id'])

    for case, score in l4_results:
        combined_scores[case['case_id']] += score * 0.3
        layer_hits['L4_工站上下文'].add(case['case_id'])

    # 排序取 Top-K
    sorted_cases = sorted(combined_scores.items(), key=lambda x: x[1], reverse=True)[:top_k]

    # 查找案例详情
    case_map = {c['case_id']: c for c in cases}
    top_matches = []
    for case_id, score in sorted_cases:
        if case_id in case_map:
            top_matches.append({
                'case': case_map[case_id],
                'combined_score': round(score, 3),
                'matched_layers': [layer for layer, ids in layer_hits.items() if case_id in ids],
            })

    return {
        'l1_count': len(l1_results),
        'l2_count': len(l2_results),
        'l3_count': len(l3_results),
        'l4_count': len(l4_results),
        'top_matches': top_matches,
    }


# ============================================================
# 主分析函数
# ============================================================
def analyze_historical_match(
    lines: List[str],
    source_date: date,
    source_file: Path,
    cases: List[Dict],
) -> List[Dict]:
    """
    对日志中的错误事件进行历史匹配分析。
    """
    error_events, alarm_signals, step_events = scan_log(lines, source_date, source_file)
    correlated_errors, _ = correlate_events(error_events, alarm_signals)

    all_matches = []
    for evt in correlated_errors:
        event_idx = evt['line_no'] - 1
        consequences = trace_consequences(lines, event_idx, evt['timestamp'], 120)

        match_result = find_matches(evt, cases)
        all_matches.append({
            'event': evt,
            'match_result': match_result,
            'consequences': consequences[:10],
        })

    return all_matches


# ============================================================
# Markdown 报告生成
# ============================================================
def generate_markdown_report(
    all_matches: List[Dict],
    output_path: str,
    source_files: List[Tuple[date, Path]],
    total_lines: int,
    total_cases: int,
):
    """生成历史相似匹配 Markdown 报告"""
    lines = []
    lines.append('# PLC 产线 — 历史故障相似匹配报告')
    lines.append('')
    lines.append('## 报告元信息')
    lines.append('')
    date_range_str = format_date_range([d for d, _ in source_files])
    lines.append(f'- 分析日期: {date_range_str}')
    lines.append(f'- 日志文件数: {len(source_files)}')
    lines.append(f'- 总日志行数: {total_lines}')
    lines.append(f'- 历史案例库: {total_cases} 条')
    lines.append(f'- 生成时间: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}')
    lines.append('')

    # 一、匹配总览
    lines.append('## 一、匹配结果总览')
    lines.append('')

    total_matched = sum(1 for m in all_matches if m['match_result']['top_matches'])
    lines.append(f'| 指标 | 数值 |')
    lines.append(f'|------|------|')
    lines.append(f'| 当前事件数 | {len(all_matches)} |')
    lines.append(f'| 找到历史匹配 | {total_matched} |')
    lines.append(f'| 无匹配事件 | {len(all_matches) - total_matched} |')
    lines.append('')

    # 二、逐事件匹配详情
    lines.append('## 二、逐事件历史匹配分析')
    lines.append('')

    for i, item in enumerate(all_matches, 1):
        evt = item['event']
        mr = item['match_result']

        lines.append(f'### 事件 #{i} — ERROR {evt.get("code", "-")}')
        lines.append('')
        lines.append(f'- **时间**: {fmt_time(evt.get("timestamp"))}')
        lines.append(f'- **内容**: {evt.get("content", "")[:100]}')
        lines.append(f'- **L1 精确匹配**: {mr["l1_count"]} 条')
        lines.append(f'- **L2 文本匹配**: {mr["l2_count"]} 条 (阈值 >{JACCARD_SIMILARITY_THRESHOLD:.0%})')
        lines.append(f'- **L3 步序匹配**: {mr["l3_count"]} 条')
        lines.append(f'- **L4 上下文匹配**: {mr["l4_count"]} 条')
        lines.append('')

        top_matches = mr['top_matches']
        if top_matches:
            lines.append('#### 🔍 Top 相似案例')
            lines.append('')
            for rank, match in enumerate(top_matches[:5], 1):
                case = match['case']
                score = match['combined_score']
                layers = ', '.join(match['matched_layers'])
                star = '⭐' if score >= 1.0 else '🟡' if score >= 0.5 else '🟢'
                lines.append(f'**#{rank}** {star} 综合分: {score:.2f} (命中: {layers})')
                lines.append(f'- 案例ID: {case["case_id"]}')
                lines.append(f'- 来源: {case["source_file"]} ({case["report_date"]})')
                lines.append(f'- 错误码: {", ".join(case["error_codes"]) if case["error_codes"] else "无"}')
                lines.append(f'- 工站: {case["station"] or "未知"}')
                lines.append(f'- 摘要: {case["summary"][:100]}')
                lines.append('')
        else:
            lines.append('> ⚠️ 未匹配到历史相似案例')
            lines.append('> ')
            lines.append('> 建议：将此案例记录到经验库以备后续参考。')
            lines.append('')

    # 三、匹配统计
    lines.append('## 三、各层匹配命中统计')
    lines.append('')
    l1_total = sum(m['match_result']['l1_count'] for m in all_matches)
    l2_total = sum(m['match_result']['l2_count'] for m in all_matches)
    l3_total = sum(m['match_result']['l3_count'] for m in all_matches)
    l4_total = sum(m['match_result']['l4_count'] for m in all_matches)

    lines.append('| 匹配层 | 总命中次数 | 说明 |')
    lines.append('|--------|------------|------|')
    lines.append(f'| L1 精确错误码 | {l1_total} | 错误码完全相同 |')
    lines.append(f'| L2 文本相似度 | {l2_total} | Jaccard > {JACCARD_SIMILARITY_THRESHOLD:.0%} |')
    lines.append(f'| L3 步序序列 | {l3_total} | 步序集合 Jaccard |')
    lines.append(f'| L4 工站上下文 | {l4_total} | 工站 + 关键词匹配 |')
    lines.append('')

    # 总结
    lines.append('## 四、分析总结')
    lines.append('')
    if total_matched > 0:
        top_events = [m for m in all_matches if m['match_result']['top_matches']]
        lines.append(f'- ✅ {total_matched}/{len(all_matches)} 个事件找到历史参考案例')
        for m in top_events[:3]:
            evt = m['event']
            best = m['match_result']['top_matches'][0]
            lines.append(f'  - ERROR {evt.get("code", "-")} → 参考 {best["case"]["case_id"]} (分数: {best["combined_score"]:.2f})')
    else:
        lines.append('- ⚠️ 所有事件均为新型故障，建议更新经验库。')
    lines.append('')

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    print(f'\n✅ Markdown 报告已保存到: {output_path}')


# ============================================================
# 主函数
# ============================================================
def main():
    parser = argparse.ArgumentParser(description='PLC 产线历史故障相似匹配工具')
    parser.add_argument('--build-index', action='store_true',
                        help='扫描历史报告构建故障案例索引 (data/fault_case_index.json)')
    add_common_cli_args(parser)
    args = parser.parse_args()

    # 索引构建模式
    if args.build_index:
        build_fault_index()
        return

    if args.date and not args.period:
        args.period = args.date

    # 加载索引
    if not FAULT_CASE_INDEX_PATH.exists():
        print('[ERROR] 故障案例索引不存在。请先运行 --build-index 构建索引。')
        print(f'   python match_historical_faults.py --build-index')
        return

    with open(FAULT_CASE_INDEX_PATH, 'r', encoding='utf-8') as f:
        index = json.load(f)

    cases = index.get('cases', [])
    print(f'[索引] 已加载 {len(cases)} 条历史案例')

    dates = build_date_list(args)
    if not dates:
        print('[ERROR] 未解析到有效日期，请检查输入参数。')
        return

    source_files = get_log_files_for_dates(dates)
    if not source_files:
        print('[ERROR] 未找到任何对应的日志文件。')
        return

    all_matches = []
    total_lines = 0

    for source_date, path in source_files:
        print(f'[加载] 日志文件: {path}')
        lines_data = load_log(str(path))
        total_lines += len(lines_data)
        print(f'       共 {len(lines_data)} 行')

        print(f'[分析] 历史故障匹配...')
        day_matches = analyze_historical_match(lines_data, source_date, path, cases)
        all_matches.extend(day_matches)

    output_path = resolve_output_path(args, dates, '_historical')
    generate_markdown_report(all_matches, str(output_path), source_files, total_lines, len(cases))


if __name__ == '__main__':
    main()
