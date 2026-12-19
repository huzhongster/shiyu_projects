# -*- coding: utf-8 -*-
"""
路由返回字段丰富 — 共享工具函数
================================
纯函数集合，供 production / supply / trace / quality / seat 各路由复用，
用于在现有数据库字段之上派生前端友好的展示字段（进度、剩余天数、
逾期标记、汇总统计等）。不依赖任何 DB / InfluxDB 连接。

约定：
  - 所有函数对缺失字段返回 None（或安全默认值），绝不抛异常；
  - 派生字段一律以新增 key 形式挂在原 dict 上，不改写原有字段。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Optional

# ── 状态/班次等展示标签 ──
ORDER_STATUS_LABELS = {
    "planned": "已排程", "released": "已下达", "in_progress": "生产中",
    "completed": "已完成", "cancelled": "已取消",
}
ECN_STATUS_LABELS = {
    "draft": "草稿", "review": "评审中", "approved": "已批准",
    "rejected": "已驳回", "implemented": "已实施",
}
PO_STATUS_LABELS = {
    "draft": "草稿", "issued": "已下达", "in_transit": "在途",
    "received": "已到货", "cancelled": "已取消",
}
PO_DELIVERY_STATUS_LABELS = {
    "received": "已到货", "cancelled": "已取消", "on_time": "准时到货",
    "late": "延期到货", "overdue": "已逾期", "urgent": "即将到货",
    "pending": "待交付",
}
RISK_LEVEL_LABELS = {"high": "高", "medium": "中", "low": "低"}
SHIFT_LABELS = {"A": "白班", "B": "夜班"}
MAINTAIN_STATUS_LABELS = {
    "planned": "计划中", "done": "已完成", "overdue": "已逾期", "cancelled": "已取消",
}
WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def to_num(v: Any) -> Optional[float]:
    """安全转数值（None/空串/非数值 → None）。"""
    if v is None:
        return None
    try:
        f = float(v)
        return f
    except (TypeError, ValueError):
        return None


def parse_date(v: Any) -> Optional[date]:
    """安全解析日期（str/datetime/date → date；None/非法 → None）。"""
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def days_between(v: Any, ref: Optional[date] = None) -> Optional[int]:
    """v - ref 的天数（v 在未来为正、过去为负）；ref 默认今天。"""
    d = parse_date(v)
    if d is None:
        return None
    ref = ref or date.today()
    return (d - ref).days


def pct(numer: Any, denom: Any, ndigits: int = 1) -> Optional[float]:
    """百分比 numer/denom*100；denom 缺失/<=0/非数值 → None。"""
    n, d = to_num(numer), to_num(denom)
    if n is None or d is None or d <= 0:
        return None
    return round(n / d * 100.0, ndigits)


def money(v: Any, ndigits: int = 2) -> Optional[float]:
    """金额四舍五入；None → None。"""
    n = to_num(v)
    return round(n, ndigits) if n is not None else None


def split_list(v: Any, sep: str = ",") -> list[str]:
    """逗号分隔字符串 → 列表（去空白、去空项）；None → []。"""
    if not v:
        return []
    return [s.strip() for s in str(v).split(sep) if s.strip()]


def weekday_cn(v: Any) -> Optional[str]:
    """日期 → 中文星期；None/非法 → None。"""
    d = parse_date(v)
    return WEEKDAY_CN[d.weekday()] if d else None


def bool_or_none(v: Any) -> Optional[bool]:
    """宽松布尔：True/1/非空数值 → True；False/0/'' → False；None → None。"""
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    n = to_num(v)
    if n is not None:
        return n != 0
    return bool(v)
