#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PLC 产线日志分析 — 公共工具模块
=================================
提供所有 root-cause-analysis 技能脚本共用的：
  - 日志解析函数（时间戳、日志级别、报警信号、状态变化、步序）
  - 日期范围解析（中文日期、月份、星期、区间）
  - 日志文件定位与读取（自动检测 UTF-8/GBK 编码）
  - 统一数据结构（AlarmEvent, StateTransition）
  - 报警分类（硬件层/参数层/工况层/运维层）

可被以下脚本导入使用：
  - extract_alarm_events.py
  - identify_fault_phenomena.py
  - trace_root_cause_layers.py
  - analyze_fault_correlation.py
  - match_historical_faults.py
  - quantify_root_cause_credibility.py
  - review_fault_closure.py
"""

from __future__ import annotations

import argparse
import calendar
import re
import os
from pathlib import Path
from datetime import datetime, timedelta, date
from collections import defaultdict
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Tuple, Any

# ============================================================
# 路径配置
# ============================================================
_BASE_DIR = Path(__file__).resolve().parents[3]
LOG_ROOT = _BASE_DIR / "data" / "Log" / "Log"
DATA_ROOT = _BASE_DIR / "data"
OUTPUT_ROOT = _BASE_DIR

# 报警分析上下文窗口（行数，前后各多少行）
CONTEXT_LINES = 6

# 时间线迁移分析窗口（秒，报警后多少秒内追踪后果）
TRACKING_WINDOW_SEC = 30

# 隐性失效判定：无报警但产线停滞超过此阈值(秒)
STEALTH_STALL_THRESHOLD_SEC = 60

# 间歇性故障判定：报警自恢复时间阈值(秒)
INTERMITTENT_RECOVER_SEC = 30

# 间歇性故障判定：24小时内反复出现次数阈值
INTERMITTENT_REPEAT_COUNT = 3

# 启停异常判定：设备运行最短时间阈值(秒)
MIN_RUN_DURATION_SEC = 5

# 设备卡顿判定：翻转检测窗口(秒)
JITTER_WINDOW_SEC = 10

# 设备卡顿判定：窗口内最少翻转次数
JITTER_MIN_FLIPS = 3

# 节拍变慢判定：偏离历史均值的 σ 倍数
TAKT_SLOW_SIGMA = 2.0

# 参数偏移判定：偏离基线的 σ 倍数
PARAM_DRIFT_SIGMA = 2.0

# 连锁故障追踪窗口（秒，较一般传导窗口更长）
CASCADE_WINDOW_SEC = 120

# 故障关联时间窗口（秒，用于共现矩阵）
CO_OCCURRENCE_WINDOW_SEC = 300  # 5分钟

# 批量共性故障判定：窗口内最少同类事件数
BATCH_COMMON_MIN_COUNT = 2

# 历史匹配 Jaccard 相似度阈值
JACCARD_SIMILARITY_THRESHOLD = 0.6

# 根因可信度五因子权重
CREDIBILITY_WEIGHTS = {
    'evidence_sufficiency': 0.30,   # 证据充分度
    'causal_completeness': 0.25,    # 因果完整性
    'historical_frequency': 0.20,   # 历史频率
    'temporal_alignment': 0.15,     # 时间一致性
    'exclusivity': 0.10,            # 排他性
}

# 误告警判定：报警信号持续时间阈值(秒)
FALSE_ALARM_DURATION_SEC = 1.0


# ============================================================
# 统一数据结构
# ============================================================
@dataclass
class AlarmEvent:
    """统一的报警事件数据结构"""
    line_no: int
    timestamp: Optional[datetime]
    level: str = ''           # ERROR / WARN / INFO / ALARM
    code: str = ''            # 错误码（ERROR级别）
    content: str = ''         # 原始日志内容
    description: str = ''     # 报警描述
    source_date: Optional[date] = None
    source_file: str = ''
    category: str = ''        # 分类: hardware / parameter / condition / maintenance
    priority: str = ''        # P0/P1/P2/P3
    related_signals: List[Dict] = field(default_factory=list)
    step_context: List[Dict] = field(default_factory=list)
    consequences: List[Dict] = field(default_factory=list)


@dataclass
class StateTransition:
    """状态变迁数据结构"""
    line_no: int
    timestamp: Optional[datetime]
    state_name: str           # 状态名（如 组装段_Running）
    old_value: int = -1
    new_value: int = -1
    device: str = ''          # 所属设备/子系统


# ============================================================
# 正则表达式定义
# ============================================================

# 日志行时间戳解析
TIMESTAMP_RE = re.compile(r'\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),(\d{3})\]\s*\[(\w+)\]\s*(.*)')

# 报警信号模式
ALARM_SIGNAL_PATTERNS = [
    (re.compile(r'(.+?)报警\s*:\s*1\b'), '设备报警'),
    (re.compile(r'(.+?Alarm)\s*:\s*1\b'), '子系统报警'),
    (re.compile(r'来自机器人(\d+)\s+bAlarm\s*:\s*1\b'), '机器人# 本体报警'),
    (re.compile(r'来自机器人(\d+)\s+执行功能码报警\s*:\s*1\b'), '机器人# 功能码报警'),
    (re.compile(r'(OK皮带满料报警)\s*:\s*1\b'), '满料报警'),
    (re.compile(r'(NG皮带满料报警)\s*:\s*1\b'), '满料报警'),
]

# 系统关键状态变化（用来追踪报警传导）
STATUS_PATTERNS = {
    '组装段_Running': re.compile(r'组装段\s+Running\s*:\s*(\d+)'),
    '组装段_Alarm': re.compile(r'组装段\s+Alarm\s*:\s*(\d+)'),
    '组装段_Paused': re.compile(r'组装段\s+Paused\s*(\d+)'),
    'Heatink_报警': re.compile(r'Heatink报警\s*:\s*(\d+)'),
    'Heatink_暂停': re.compile(r'Heatink暂停\s*:\s*(\d+)'),
    'Heatink_运行中': re.compile(r'Heatink运行中\s*:\s*(\d+)'),
    'AutoCover右_报警': re.compile(r'AutoCover右报警\s*:\s*(\d+)'),
    'AutoCover右_暂停': re.compile(r'AutoCover右暂停\s*:\s*(\d+)'),
    'AutoCover右_运行中': re.compile(r'AutoCover右运行中\s*:\s*(\d+)'),
    'AutoCover左_报警': re.compile(r'AutoCover左报警\s*:\s*(\d+)'),
    'AutoCover左_暂停': re.compile(r'AutoCover左暂停\s*:\s*(\d+)'),
    'AutoCover左_运行中': re.compile(r'AutoCover左运行中\s*:\s*(\d+)'),
    '机器人1_移动激活': re.compile(r'来自机器人1\s+程序移动激活\s*:\s*(\d+)'),
    '机器人2_移动激活': re.compile(r'来自机器人2\s+程序移动激活\s*:\s*(\d+)'),
    '机器人4_移动激活': re.compile(r'来自机器人4\s+程序移动激活\s*:\s*(\d+)'),
    '机器人1_程序运行中': re.compile(r'来自机器人1\s+程序运行中\s*:\s*(\d+)'),
    '机器人2_程序运行中': re.compile(r'来自机器人2\s+程序运行中\s*:\s*(\d+)'),
    '机器人4_程序运行中': re.compile(r'来自机器人4\s+程序运行中\s*:\s*(\d+)'),
    '成品上料_运行中': re.compile(r'成品上料\s+运行中\s*:\s*(\d+)'),
    '成品上料_报警': re.compile(r'成品上料\s+报警\s*:\s*(\d+)'),
    'OK皮带满料': re.compile(r'OK皮带满料报警\s*:\s*(\d+)'),
    'NG皮带满料': re.compile(r'NG皮带满料报警\s*:\s*(\d+)'),
}

# PLC 步序/步骤相关模式
STEP_PATTERNS = [
    (re.compile(r'步序\s*[：:]\s*(\d+)'), '步序'),
    (re.compile(r'Step\s*[：:]\s*(\d+)', re.IGNORECASE), 'Step'),
    (re.compile(r'当前步\s*[：:]\s*(\d+)'), '当前步'),
    (re.compile(r'进入步\s*[：:]\s*(\d+)'), '进入步'),
    (re.compile(r'步\s*[：:]\s*(\d+)'), '步'),
    (re.compile(r'Step\s*[-_]\s*(\d+)', re.IGNORECASE), 'Step'),
    (re.compile(r'步骤\s*[：:]\s*(\d+)'), '步骤'),
    (re.compile(r'(\w+)步序\s*[：:]\s*(\d+)'), '设备步序'),
    (re.compile(r'(\w+)Step\s*[：:]\s*(\d+)', re.IGNORECASE), '设备Step'),
]

# 常见噪声关键词
NOISE_TERMS = [
    '检测段',
    '检测段 Alarm',
    '检测段_Alarm',
    '检测段_Left_Waiting_Robot',
]

# 硬件层关键词
HARDWARE_KEYWORDS = [
    '电机', '传感器', '阀门', '线路', '模块', '老化', '继电器',
    '光幕', '光栅', '伺服', '变频器', '气缸', '电磁阀',
    '接触器', '断路器', '保险', '电缆', '接头', '端子',
    'motor', 'sensor', 'valve', 'relay', 'cylinder', 'servo',
    '变频', '驱动器', '编码器',
]

# 参数层关键词
PARAM_KEYWORDS = [
    '参数', '配置', '设定', '阈值', '偏移', '漂移',
    '参数错误', '配置错误', '误修改', '步序', 'Step',
    '转速', '压力', '温度', '流量', '位置',
    'param', 'config', 'setting', 'threshold', 'offset',
]

# 工况层关键词
CONDITION_KEYWORDS = [
    '负载', '满料', '堵料', '卡料', '过载',
    '工序', '匹配', '启停', '频次', '节拍',
    '产能', '速度', '周期', '负荷',
    'load', 'overload', 'jam', 'cycle', 'speed',
]

# 运维层关键词
MAINTENANCE_KEYWORDS = [
    '保养', '维修', '更换', '调试', '校准',
    '逾期', '老化', '磨损', '定期', '巡检',
    '润滑', '清洁', '点检', '备件',
    'maintenance', 'repair', 'replace', 'calibrate', 'wear',
]

# 噪声关键词列表（用于 detect_alarm）
NOISE_TERMS = [
    '检测段',
    '检测段 Alarm',
    '检测段_Alarm',
    '检测段_Left_Waiting_Robot',
]

# 设备名称 → 所在层级映射
DEVICE_LAYER_MAP = {
    '机器人': '硬件层',
    '皮带': '硬件层',
    '光幕': '硬件层',
    '安全继电器': '硬件层',
    'AutoCover': '硬件层',
    'Heatink': '硬件层',
    '成品上料': '硬件层',
    '组装段': '工况层',
}


# ============================================================
# 核心日志解析函数
# ============================================================

def parse_timestamp(line: str) -> Optional[datetime]:
    """从日志行中提取时间戳"""
    m = TIMESTAMP_RE.search(line)
    if m:
        dt_str = m.group(1)
        ms_str = m.group(2)
        try:
            dt = datetime.strptime(dt_str, '%Y-%m-%d %H:%M:%S')
            dt = dt.replace(microsecond=int(ms_str) * 1000)
            return dt
        except:
            pass
    return None


def parse_log_level(line: str) -> str:
    """提取日志级别 (INFO / ERROR / WARN)"""
    m = TIMESTAMP_RE.search(line)
    if m:
        return m.group(3)
    return ''


def parse_content(line: str) -> str:
    """提取日志内容（去掉时间戳和级别前缀）"""
    m = TIMESTAMP_RE.search(line)
    if m:
        return m.group(4)
    return line


def detect_alarm(line: str) -> Optional[str]:
    """检测一行是否是报警信号，返回报警描述"""
    for pattern, desc_tmpl in ALARM_SIGNAL_PATTERNS:
        m = pattern.search(line)
        if m:
            groups = m.groups()
            if '#' in desc_tmpl and groups:
                description = desc_tmpl.replace('#', groups[0])
            elif groups:
                description = groups[0]
            else:
                description = desc_tmpl

            # 若描述或原始行中包含噪声关键词，则视为非报警，忽略
            for term in NOISE_TERMS:
                if term in description or term in line:
                    return None

            return description
    return None


def detect_status_changes(line: str) -> Dict[str, int]:
    """检测一行中的关键状态值"""
    changes = {}
    for name, pattern in STATUS_PATTERNS.items():
        m = pattern.search(line)
        if m:
            changes[name] = int(m.group(1))
    return changes


def detect_step_info(line: str) -> Optional[Dict[str, str]]:
    """
    检测一行中是否包含步序/步骤信息，返回步序详情。
    返回格式: {'step_number': '12', 'step_type': '步序', 'device': '组装段', 'raw': '...'}
    """
    for pattern, step_type in STEP_PATTERNS:
        m = pattern.search(line)
        if m:
            groups = m.groups()
            result = {'step_type': step_type, 'raw': line.strip()}
            if len(groups) == 2:
                result['device'] = groups[0]
                result['step_number'] = groups[1]
            elif len(groups) == 1:
                result['step_number'] = groups[0]
                result['device'] = ''
            return result
    return None


def extract_error_code(line: str) -> Optional[str]:
    """从ERROR行中提取错误码"""
    m = re.search(r'错误码:(\d+)', line)
    if m:
        return m.group(1)
    # 尝试匹配其他格式的错误码
    m = re.search(r'Error[:\s]*(\d+)', line, re.IGNORECASE)
    if m:
        return m.group(1)
    return None


def get_effective_timestamp(lines: List[str], idx: int, max_lookback: int = 50) -> Optional[datetime]:
    """从当前行向上查找最近的时间戳行"""
    for i in range(idx, max(-1, idx - max_lookback), -1):
        ts = parse_timestamp(lines[i])
        if ts:
            return ts
    return None


def extract_step_context(lines: List[str], event_idx: int, context_window: int = 20) -> List[Dict[str, str]]:
    """
    从报警事件行向前后搜索最近的步序上下文。
    返回步序信息列表（按行号排序，去重）。
    """
    step_contexts = []
    start = max(0, event_idx - context_window)
    end = min(len(lines), event_idx + context_window + 1)
    seen_steps = set()

    for i in range(start, end):
        step_info = detect_step_info(lines[i])
        if step_info:
            key = (step_info.get('step_number', ''), step_info.get('device', ''))
            if key not in seen_steps:
                seen_steps.add(key)
                step_info['line_no'] = i + 1
                step_info['offset'] = i - event_idx
                ts = parse_timestamp(lines[i])
                if ts is None:
                    ts = get_effective_timestamp(lines, i)
                step_info['timestamp'] = ts
                step_contexts.append(step_info)

    step_contexts.sort(key=lambda x: x['line_no'])
    return step_contexts


def fmt_time(ts: Optional[datetime]) -> str:
    """格式化时间为 HH:MM:SS.mmm"""
    if ts is None:
        return '??:??:??'
    return ts.strftime('%H:%M:%S.%f')[:-3]


# ============================================================
# 日期解析函数
# ============================================================

def parse_chinese_date(text: str, default_year: int) -> Optional[date]:
    """解析中文日期表达，返回 date 对象"""
    text = text.strip()
    patterns = [
        (r'^(\d{4})[-年](\d{1,2})[-月](\d{1,2})[日号]?$', False),
        (r'^(\d{1,2})月(\d{1,2})[日号]?$', True),
        (r'^(\d{4})-(\d{1,2})$', False),
    ]
    for pattern, use_default_year in patterns:
        m = re.match(pattern, text)
        if m:
            if len(m.groups()) == 3:
                year = int(m.group(1)) if not use_default_year else default_year
                month = int(m.group(2))
                day = int(m.group(3))
                try:
                    return date(year, month, day)
                except ValueError:
                    return None
            if len(m.groups()) == 2:
                year = int(m.group(1))
                month = int(m.group(2))
                try:
                    return date(year, month, 1)
                except ValueError:
                    return None
    return None


def parse_month_expression(text: str, default_year: int) -> Optional[Tuple[date, date]]:
    """解析月份表达，返回 (月初, 月末)"""
    text = text.strip()
    m = re.match(r'^(\d{4})[-年]?(\d{1,2})月?$', text)
    if m:
        year = int(m.group(1))
        month = int(m.group(2))
    else:
        m2 = re.match(r'^(\d{1,2})月$', text)
        if m2:
            year = default_year
            month = int(m2.group(1))
        else:
            return None
    try:
        start = date(year, month, 1)
        last_day = calendar.monthrange(year, month)[1]
        end = date(year, month, last_day)
        return start, end
    except ValueError:
        return None


def weekday_name_to_index(name: str) -> Optional[int]:
    """星期中文名 → 数字 (0=周一, 6=周日)"""
    mapping = {
        '周一': 0, '星期一': 0, '周二': 1, '星期二': 1,
        '周三': 2, '星期三': 2, '周四': 3, '星期四': 3,
        '周五': 4, '星期五': 4, '周六': 5, '星期六': 5,
        '周日': 6, '星期日': 6, '周天': 6, '星期天': 6,
    }
    return mapping.get(name)


def build_dates_from_weekday_range(start_date: date, end_date: date, weekdays: List[int]) -> List[date]:
    """在日期范围内筛选指定星期"""
    result = []
    current = start_date
    while current <= end_date:
        if current.weekday() in weekdays:
            result.append(current)
        current += timedelta(days=1)
    return result


def normalize_period_expression(expr: str) -> str:
    """标准化时间表达式"""
    return expr.replace(' ', '').replace('至', '到').replace('~', '到').replace('，', ',')


def parse_period_expression(expr: str) -> List[date]:
    """
    解析完整的时间范围表达式，返回日期列表。
    支持: 日期范围、月份、星期、最近N天、单个日期等
    """
    expr = normalize_period_expression(expr)
    today = date.today()
    if not expr:
        return [today]

    # 单个日期列表（逗号分隔）
    if ',' in expr and '到' not in expr:
        dates = []
        for part in expr.split(','):
            d = parse_chinese_date(part, today.year)
            if d:
                dates.append(d)
        if dates:
            return sorted(set(dates))

    # 日期范围: A到B
    m = re.match(r'^(.*)到(.*)$', expr)
    if m:
        left = m.group(1)
        right = m.group(2)
        left_date = parse_chinese_date(left, today.year)
        right_date = parse_chinese_date(right, today.year)
        if left_date and right_date:
            if left_date > right_date:
                left_date, right_date = right_date, left_date
            days = (right_date - left_date).days
            return [left_date + timedelta(days=i) for i in range(days + 1)]

    # 月份表达
    month_range = parse_month_expression(expr, today.year)
    if month_range:
        start_date, end_date = month_range
        days = (end_date - start_date).days
        return [start_date + timedelta(days=i) for i in range(days + 1)]

    # 相对时间：最近N天 / 过去N天
    m = re.match(r'^(最近|过去)(\d+)天$', expr)
    if m:
        days = int(m.group(2))
        return [today - timedelta(days=i) for i in range(days)] if days > 0 else [today]

    # 星期范围
    if expr in ('工作日', '周一到周五', '星期一到星期五'):
        start = today - timedelta(days=today.weekday())
        end = start + timedelta(days=4)
        return build_dates_from_weekday_range(start, end, [0, 1, 2, 3, 4])
    if expr in ('周末', '星期六星期日', '星期天星期六'):
        start = today - timedelta(days=today.weekday())
        end = start + timedelta(days=6)
        return build_dates_from_weekday_range(start, end, [5, 6])

    m = re.match(r'^(周[一二三四五六日天])(到|至)(周[一二三四五六日天])$', expr)
    if m:
        start_w = weekday_name_to_index(m.group(1))
        end_w = weekday_name_to_index(m.group(3))
        if start_w is not None and end_w is not None:
            start = today - timedelta(days=(today.weekday() - start_w) % 7)
            end = start + timedelta(days=(end_w - start_w) % 7)
            if end < start:
                end += timedelta(days=7)
            return build_dates_from_weekday_range(start, end, list(range(start_w, end_w + 1)))

    # 单个日期
    single = parse_chinese_date(expr, today.year)
    if single:
        return [single]

    return [today]


def build_date_list(args: argparse.Namespace) -> List[date]:
    """
    从命令行参数构建日期列表。
    兼容 extract_alarm_events.py 的所有参数格式
    """
    today = date.today()
    if args.period:
        return parse_period_expression(args.period)
    if hasattr(args, 'dates') and args.dates:
        date_parts = [p.strip() for p in re.split('[,;|]', args.dates) if p.strip()]
        dates = []
        for part in date_parts:
            d = parse_chinese_date(part, today.year)
            if d:
                dates.append(d)
        return sorted(set(dates))
    if hasattr(args, 'start_date') and hasattr(args, 'end_date') and args.start_date and args.end_date:
        start = parse_chinese_date(args.start_date, today.year)
        end = parse_chinese_date(args.end_date, today.year)
        if start and end:
            if start > end:
                start, end = end, start
            return [start + timedelta(days=i) for i in range((end - start).days + 1)]
    if hasattr(args, 'month') and args.month:
        month_range = parse_month_expression(args.month, today.year)
        if month_range:
            start, end = month_range
            return [start + timedelta(days=i) for i in range((end - start).days + 1)]
    if hasattr(args, 'weekday') and args.weekday:
        weekdays = []
        for token in re.split('[,;|]', args.weekday):
            token = token.strip()
            idx = weekday_name_to_index(token)
            if idx is not None:
                weekdays.append(idx)
        if weekdays and hasattr(args, 'start_date') and hasattr(args, 'end_date') and args.start_date and args.end_date:
            start = parse_chinese_date(args.start_date, today.year)
            end = parse_chinese_date(args.end_date, today.year)
            if start and end:
                return build_dates_from_weekday_range(start, end, weekdays)
    return [today]


# ============================================================
# 文件操作函数
# ============================================================

def get_log_files_for_dates(dates: List[date]) -> List[Tuple[date, Path]]:
    """根据日期列表查找对应日志文件"""
    results = []
    for source_date in sorted(set(dates)):
        pattern = f'log_{source_date.strftime("%Y-%m-%d")}.log*'
        matched = sorted(LOG_ROOT.glob(pattern))
        if matched:
            for path in matched:
                results.append((source_date, path))
        else:
            print(f'[WARN] 未找到日志文件: {source_date}')
    return results


def load_log(filepath: str) -> List[str]:
    """加载日志文件（自动检测 UTF-8/GBK 编码）"""
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            return f.readlines()
    except (UnicodeDecodeError, UnicodeError):
        with open(filepath, 'r', encoding='gbk') as f:
            return f.readlines()


def find_log_files_for_date(date_str: str) -> List[Path]:
    """根据日期字符串查找对应的日志文件"""
    pattern = f"log_{date_str}.log*"
    return sorted(LOG_ROOT.glob(pattern))


# ============================================================
# 报警分类函数
# ============================================================

def classify_alarm_category(alarm_desc: str, content: str = '') -> str:
    """
    根据报警描述和日志内容判断故障所属层级。

    Returns:
        'hardware'   — 硬件层（电机/传感器/阀门/线路/模块）
        'parameter'  — 参数层（工艺参数漂移/PLC配置/上位机参数）
        'condition'  — 工况层（负载/工序匹配/启停频次）
        'maintenance' — 运维层（保养逾期/配件老化/调试不当）
        'unknown'    — 无法判定
    """
    combined = f"{alarm_desc} {content}".lower()

    # 先按设备名称映射快速分类
    for device, layer in DEVICE_LAYER_MAP.items():
        if device in alarm_desc or device in content:
            if layer == '硬件层':
                return 'hardware'
            elif layer == '工况层':
                return 'condition'

    # 关键词匹配（按优先级: 硬件 > 参数 > 工况 > 运维）
    for kw in HARDWARE_KEYWORDS:
        if kw.lower() in combined:
            return 'hardware'

    for kw in PARAM_KEYWORDS:
        if kw.lower() in combined:
            return 'parameter'

    for kw in CONDITION_KEYWORDS:
        if kw.lower() in combined:
            return 'condition'

    for kw in MAINTENANCE_KEYWORDS:
        if kw.lower() in combined:
            return 'maintenance'

    return 'unknown'


def classify_alarm_priority(event: Dict) -> str:
    """
    根据报警事件判定优先级。

    Returns:
        'P0' — 紧急（全线停机、安全相关）
        'P1' — 高（单站停机、关键设备停）
        'P2' — 中（降速运行、报警但不影响运行）
        'P3' — 低（纯报警信号、瞬时恢复）
    """
    content = event.get('content', '')
    desc = event.get('description', '')
    level = event.get('level', '')
    combined = f"{content} {desc}"

    # P0: 全线停机信号
    if 'Running' in combined and '0' in combined and ('组装段' in combined):
        return 'P0'
    if '安全光幕' in combined or '安全继电器' in combined:
        return 'P0'
    if level == 'ERROR':
        return 'P0'

    # P1: 单站/单设备停机
    if '机器人' in combined and ('报警' in combined or 'Alarm' in combined):
        return 'P1'
    if 'AutoCover' in combined and '暂停' in combined:
        return 'P1'

    # P2: 满料报警等降速信号
    if '满料' in combined or '等待' in combined:
        return 'P2'

    # P3: 其余
    return 'P3'


def get_alarm_layer_name(category: str) -> str:
    """获取故障层级中文名"""
    mapping = {
        'hardware': '硬件层',
        'parameter': '参数层',
        'condition': '工况层',
        'maintenance': '运维层',
        'unknown': '未知',
    }
    return mapping.get(category, '未知')


def get_priority_display(priority: str) -> str:
    """获取优先级带 emoji 的展示文本"""
    mapping = {
        'P0': '🔴 P0 紧急',
        'P1': '🟠 P1 高',
        'P2': '🟡 P2 中',
        'P3': '🟢 P3 低',
    }
    return mapping.get(priority, priority)


# ============================================================
# 统计工具函数
# ============================================================

def compute_rolling_stats(values: List[float], window_size: int = 10) -> List[Tuple[float, float]]:
    """计算滑动窗口均值和标准差"""
    stats = []
    for i in range(len(values)):
        win = values[max(0, i - window_size + 1):i + 1]
        if len(win) >= 2:
            mean_val = sum(win) / len(win)
            # 样本标准差
            variance = sum((x - mean_val) ** 2 for x in win) / (len(win) - 1)
            std_val = variance ** 0.5
            stats.append((mean_val, std_val))
        else:
            stats.append((values[i], 0.0))
    return stats


def compute_jaccard_similarity(set1: set, set2: set) -> float:
    """计算 Jaccard 相似度"""
    if not set1 or not set2:
        return 0.0
    intersection = len(set1 & set2)
    union = len(set1 | set2)
    return intersection / union if union > 0 else 0.0


def extract_ngram_keywords(text: str, n: int = 2) -> set:
    """从文本中提取 n-gram 关键词集合"""
    # 中文按字符切分
    chars = list(text.replace(' ', ''))
    ngrams = set()
    for i in range(len(chars) - n + 1):
        ngrams.add(''.join(chars[i:i + n]))
    return ngrams


# ============================================================
# 报告输出辅助
# ============================================================

def ensure_output_dir(path: Path) -> Path:
    """确保输出目录存在"""
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def resolve_output_path(args: argparse.Namespace, dates: List[date], suffix: str = '') -> Path:
    """
    解析输出路径（兼容 --output 和 --output-dir 参数）。

    Args:
        args: argparse 解析后的参数对象
        dates: 分析日期列表
        suffix: 文件名后缀（如 '_phenomena', '_layers'）

    Returns:
        输出文件 Path
    """
    if hasattr(args, 'output') and args.output:
        output_path = Path(args.output)
    else:
        label = dates[0].strftime('%Y%m%d')
        if len(dates) > 1:
            label = f"{dates[0].strftime('%Y%m%d')}_{dates[-1].strftime('%Y%m%d')}"
        output_path = Path(f'alarm_analysis_report{suffix}_{label}.md')

    if hasattr(args, 'output_dir') and args.output_dir:
        output_path = Path(args.output_dir) / output_path.name

    if output_path.suffix.lower() != '.md':
        output_path = output_path.with_suffix('.md')

    return ensure_output_dir(output_path)


def add_common_cli_args(parser: argparse.ArgumentParser):
    """为 CLI 工具添加公共的时间范围参数"""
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
                        help='输出报告文件名')
    parser.add_argument('--output-dir', type=str, default=None,
                        help='输出报告目录')


# ============================================================
# 初始化辅助
# ============================================================

def init_logging(name: str = 'root_cause_analysis'):
    """初始化日志"""
    import logging
    logging.basicConfig(
        level=logging.INFO,
        format='[%(asctime)s] [%(name)s] %(levelname)s: %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
    )
    return logging.getLogger(name)


# ============================================================
# 格式化工具
# ============================================================

def format_date_range(dates: List[date]) -> str:
    """将日期列表格式化为可读范围字符串"""
    if not dates:
        return '无'
    if len(dates) == 1:
        return dates[0].strftime('%Y-%m-%d')
    return f"{dates[0].strftime('%Y-%m-%d')} ~ {dates[-1].strftime('%Y-%m-%d')}"
