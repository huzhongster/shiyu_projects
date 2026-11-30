# -*- coding: utf-8 -*-
"""离线 CSV 统计分析：不依赖 pandas / numpy。"""
from __future__ import annotations

import csv
import math
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

#: 统一「0 行」口径：空结果不等于「没有问题」，必须让调用方回去确认时间窗与筛选。
_EMPTY_HINT = (
    "**0 行数据，无法得出结论。**（读入 {rows} 行）\n"
    "> 请先确认时间窗、工序/型号筛选条件与表是否真的有该时间段的记录；"
    "不要把空结果解读为「没有异常」。"
)


def _to_float(value: str) -> float | None:
    text = (value or "").strip().replace(",", "")
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def read_rows(path: str) -> list[dict[str, str]]:
    file = Path(path)
    if not file.exists():
        raise FileNotFoundError(f"CSV 不存在：{path}")
    last_error: Exception | None = None
    for encoding in ("utf-8-sig", "gb18030", "utf-16"):
        try:
            with file.open(encoding=encoding, newline="") as fh:
                sample = fh.read(2048)
                fh.seek(0)
                dialect = _sniff(fh, sample)
                rows = [dict(row) for row in csv.DictReader(fh, dialect=dialect)]
                return [row for row in rows if any((v or "").strip() for v in row.values())]
        except UnicodeError as exc:
            last_error = exc
    raise ValueError(f"无法识别 CSV 编码：{path}（{last_error}）")


def _sniff(fh: Any, sample: str) -> Any:
    """推断 CSV dialect，单列/单行样本下退回逗号，避免 Sniffer 误判。"""
    try:
        return csv.Sniffer().sniff(sample, delimiters=",\t;")
    except csv.Error:
        first_line = sample.splitlines()[0] if sample else ""
        if any(d in first_line for d in (",", "\t", ";")):
            return csv.excel
        # 只有一列：显式指定一个不会出现在数据里的分隔符，让 DictReader 按整行取值。
        class _SingleColumn(csv.excel):
            delimiter = "\x00"

        return _SingleColumn


def numeric_column(rows: list[dict[str, str]], column: str) -> list[float]:
    if not rows:
        return []
    if column not in rows[0]:
        raise KeyError(f"列不存在：{column}；可用列：{', '.join(rows[0].keys())}")
    return [n for row in rows if (n := _to_float(row.get(column, ""))) is not None]


def summarize(path: str, columns: list[str] | None = None) -> str:
    rows = read_rows(path)
    if not rows:
        return _EMPTY_HINT.format(rows=0)
    names = columns or list(rows[0].keys())
    lines = [f"# CSV 概览", f"- 文件：`{path}`", f"- 行数：{len(rows)}", "", "| 列 | 非空 | 唯一值 | 数值数 | 均值 | 标准差 | 最小 | 最大 |", "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for name in names:
        values = [row.get(name, "").strip() for row in rows]
        nums = [n for v in values if (n := _to_float(v)) is not None]
        unique = len(set(v for v in values if v))
        mean = f"{statistics.fmean(nums):.6g}" if nums else ""
        sd = f"{statistics.stdev(nums):.6g}" if len(nums) > 1 else ""
        minimum = f"{min(nums):.6g}" if nums else ""
        maximum = f"{max(nums):.6g}" if nums else ""
        lines.append(f"| `{name}` | {sum(1 for v in values if v)} | {unique} | {len(nums)} | {mean} | {sd} | {minimum} | {maximum} |")
    return "\n".join(lines)


def _cpk_stats(values: list[float], lsl: float | None, usl: float | None) -> dict[str, Any]:
    """单组统计量。样本不足或方差为 0 时对应字段给 None，由调用方标注。"""
    stats: dict[str, Any] = {"n": len(values)}
    if len(values) < 2:
        stats.update(mean=None, sd=None, cp=None, cpk=None, low=None, high=None)
        return stats
    mean = statistics.fmean(values)
    sd = statistics.stdev(values)
    stats.update(
        mean=mean,
        sd=sd,
        low=sum(v < lsl for v in values) if lsl is not None else None,
        high=sum(v > usl for v in values) if usl is not None else None,
    )
    if sd == 0:
        stats.update(cp=None, cpk=None)
        return stats
    stats["cp"] = (usl - lsl) / (6 * sd) if lsl is not None and usl is not None else None
    parts = []
    if usl is not None:
        parts.append((usl - mean) / (3 * sd))
    if lsl is not None:
        parts.append((mean - lsl) / (3 * sd))
    stats["cpk"] = min(parts) if parts else None
    return stats


def _verdict(cpk: float | None, n: int, min_n: int) -> str:
    if n < min_n:
        return f"样本不足（{n}<{min_n}），不作判定"
    if cpk is None:
        return "不可计算"
    if cpk < 1.0:
        return "不足，过程能力不达标"
    if cpk < 1.33:
        return "偏低，需改善或加严监控"
    if cpk < 1.67:
        return "可接受，按客户要求持续监控"
    return "良好"


def cpk_by_group(
    path: str,
    value_column: str,
    group_column: str,
    lsl: float | None = None,
    usl: float | None = None,
    min_n: int = 30,
) -> str:
    """按分组列分别计算 Cpk，输出按 Cpk 升序（最差在前）的表格。"""
    rows = read_rows(path)
    if not rows:
        return _EMPTY_HINT.format(rows=0)
    if group_column not in rows[0]:
        return f"分组列 `{group_column}` 不存在；可用列：{', '.join(rows[0].keys())}"
    if lsl is not None and usl is not None and lsl >= usl:
        return f"规格限无效：LSL={lsl:g} 必须小于 USL={usl:g}。"
    if lsl is None and usl is None:
        return "未提供任何规格限，只能看分布，不能计算 Cpk。请先确认工艺卡/图纸的规格上下限。"

    buckets: dict[str, list[float]] = {}
    skipped = 0
    for row in rows:
        key = (row.get(group_column) or "").strip() or "(空)"
        value = _to_float(row.get(value_column, ""))
        if value is None:
            skipped += 1
            continue
        buckets.setdefault(key, []).append(value)
    if not buckets:
        return f"`{value_column}` 没有可用数值（跳过 {skipped} 行），无法计算。"

    records = []
    for key, values in buckets.items():
        stats = _cpk_stats(values, lsl, usl)
        records.append((key, values, stats))
    # 最差在前：可计算的 Cpk 升序，不可计算的排最后。
    records.sort(key=lambda item: (item[2]["cpk"] is None, item[2]["cpk"] if item[2]["cpk"] is not None else 0))

    header = ["组", "n", "均值", "σ", "Cp", "Cpk", "超下限", "超上限", "判定"]
    table = [header]
    for key, _values, stats in records:
        table.append([
            key,
            stats["n"],
            _fmt(stats["mean"]),
            _fmt(stats["sd"]),
            _fmt(stats["cp"], 3),
            _fmt(stats["cpk"], 3),
            "-" if stats["low"] is None else stats["low"],
            "-" if stats["high"] is None else stats["high"],
            _verdict(stats["cpk"], stats["n"], min_n),
        ])

    spec = ", ".join(
        part for part in (
            f"LSL={lsl:g}" if lsl is not None else "",
            f"USL={usl:g}" if usl is not None else "",
        ) if part
    )
    ready = sum(1 for _k, _v, s in records if s["cpk"] is not None and s["n"] >= min_n)
    lines = [
        f"# 分组过程能力：`{value_column}` 按 `{group_column}`",
        f"- 规格：{spec}",
        f"- 组数：{len(records)}；样本量达标的组：{ready}（判定门槛 n≥{min_n}）",
        f"- 总样本：{sum(s['n'] for _k, _v, s in records)} 条；非数值跳过 {skipped} 条",
        "",
        _md_table(table),
        "",
        f"> 分组必须同工序、同型号、同参数组；每组独立判定，不能把合并后的 Cpk 当作单组结论。",
    ]
    thin = [str(k) for k, _v, s in records if s["n"] < min_n]
    if thin:
        lines.append(f"> 样本不足的组：{', '.join(thin[:20])}（需扩大时间窗或按班次合并后再判定）。")
    return "\n".join(lines)


def _fmt(value: float | None, digits: int = 6) -> str:
    if value is None:
        return "-"
    return f"{value:.{digits}g}" if digits != 3 else f"{value:.3f}"


def _md_table(rows: list[list[Any]]) -> str:
    """最小 Markdown 表格渲染（首行为表头）。"""
    head = "| " + " | ".join(str(c) for c in rows[0]) + " |"
    sep = "|" + "---|" * len(rows[0])
    body = ["| " + " | ".join(str(c) for c in row) + " |" for row in rows[1:]]
    return "\n".join([head, sep, *body])


def cpk_report(
    path: str,
    value_column: str,
    lsl: float | None = None,
    usl: float | None = None,
    group_column: str = "",
    min_n: int = 30,
) -> str:
    if group_column:
        return cpk_by_group(path, value_column, group_column, lsl, usl, min_n)
    rows = read_rows(path)
    values = numeric_column(rows, value_column)
    if len(values) < 2:
        return f"有效数值不足（{len(values)} 条），无法计算能力指数。"
    if lsl is not None and usl is not None and lsl >= usl:
        return f"规格限无效：LSL={lsl:g} 必须小于 USL={usl:g}。"
    mean = statistics.fmean(values)
    sd = statistics.stdev(values)
    if sd == 0:
        return f"标准差为 0（{len(values)} 条全部相同），Cp/Cpk 不可计算。"

    lines = [
        f"# 过程能力：`{value_column}`",
        f"- 样本数：{len(values)}",
        f"- 均值：{mean:.6g}",
        f"- 样本标准差（n-1）：{sd:.6g}",
        f"- 最小值 / 最大值：{min(values):.6g} / {max(values):.6g}",
    ]
    if lsl is not None:
        lines.append(f"- 下规格限 LSL：{lsl:g}")
    if usl is not None:
        lines.append(f"- 上规格限 USL：{usl:g}")
    if lsl is not None and usl is not None:
        cp = (usl - lsl) / (6 * sd)
        lines.append(f"- Cp：{cp:.3f}")
    cpk_parts = []
    if usl is not None:
        cpk_parts.append((usl - mean) / (3 * sd))
    if lsl is not None:
        cpk_parts.append((mean - lsl) / (3 * sd))
    if cpk_parts:
        cpk = min(cpk_parts)
        lines.append(f"- Cpk：{cpk:.3f}")
        if cpk < 1.0:
            verdict = "不足，过程能力不达标"
        elif cpk < 1.33:
            verdict = "偏低，需改善或加严监控"
        elif cpk < 1.67:
            verdict = "可接受，按客户要求持续监控"
        else:
            verdict = "良好"
        lines.append(f"- 判定：{verdict}（阈值是通用经验，最终以客户/内部规范为准）")
    else:
        lines.append("- 未提供任何规格限，只能看分布，不能计算 Cpk。")

    if lsl is not None:
        lines.append(f"- 低于 LSL：{sum(v < lsl for v in values)} 条")
    if usl is not None:
        lines.append(f"- 高于 USL：{sum(v > usl for v in values)} 条")
    lines.extend(["", "## 直方图", "```text", histogram(values), "```"])
    lines.append("\n> 样本需满足过程稳定、同工序同型号同参数组；混批样本的 Cpk 不具解释力。")
    return "\n".join(lines)


def histogram(values: list[float], bins: int = 12, width: int = 42) -> str:
    if not values:
        return "无数据"
    low, high = min(values), max(values)
    if low == high:
        return f"{low:g} × {len(values)}"
    size = (high - low) / bins
    counts = [0] * bins
    for value in values:
        idx = min(int((value - low) / size), bins - 1)
        counts[idx] += 1
    peak = max(counts)
    lines = []
    for idx, count in enumerate(counts):
        start = low + idx * size
        bar = "█" * max(1, round(count / peak * width)) if count else ""
        lines.append(f"{start:10.4g} | {bar} {count}")
    return "\n".join(lines)


def pareto(path: str, category_column: str, value_column: str | None = None, top: int = 15) -> str:
    rows = read_rows(path)
    if rows and category_column not in rows[0]:
        raise KeyError(f"列不存在：{category_column}")
    counter: Counter[str] = Counter()
    for row in rows:
        key = (row.get(category_column) or "（空）").strip() or "（空）"
        weight = 1.0
        if value_column:
            weight = _to_float(row.get(value_column, "")) or 0.0
        counter[key] += weight
    total = sum(counter.values())
    if total <= 0:
        return _EMPTY_HINT.format(rows=len(rows))
    lines = [f"# Pareto：`{category_column}`", "| 排名 | 类别 | 数量 | 占比 | 累计 |", "|---:|---|---:|---:|---:|"]
    cumulative = 0.0
    for idx, (key, count) in enumerate(counter.most_common(top), 1):
        cumulative += count
        lines.append(f"| {idx} | {key} | {count:g} | {count / total:.1%} | {cumulative / total:.1%} |")
    lines.append(f"\n总计：{total:g}；类别数：{len(counter)}。")
    return "\n".join(lines)


def compare_groups(path: str, group_column: str, value_column: str, top: int = 20) -> str:
    rows = read_rows(path)
    groups: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        value = _to_float(row.get(value_column, ""))
        if value is None:
            continue
        groups[(row.get(group_column) or "（空）").strip() or "（空）"].append(value)
    if not groups:
        return _EMPTY_HINT.format(rows=len(rows))
    lines = [f"# 分组比较：`{group_column}` × `{value_column}`", "| 组 | n | 均值 | 标准差 | 最小 | 最大 |", "|---|---:|---:|---:|---:|---:|"]
    ranked = sorted(groups.items(), key=lambda item: statistics.fmean(item[1]), reverse=True)[:top]
    for key, values in ranked:
        sd = statistics.stdev(values) if len(values) > 1 else 0.0
        lines.append(f"| {key} | {len(values)} | {statistics.fmean(values):.6g} | {sd:.6g} | {min(values):.6g} | {max(values):.6g} |")
    lines.append("\n> 组间差异不代表因果；需结合工站、程序号、批次和时间窗做分层验证。")
    return "\n".join(lines)


_TIME_RE = re.compile(
    r"^\s*(\d{4})[-/\.年]?(\d{1,2})[-/\.月]?(\d{1,2})"
)


def _bucket_key(raw: str, bucket: str) -> str | None:
    """把各种时间戳归一成 YYYY-MM 或 YYYY-MM-DD。

    原先直接用 ``raw[:10]`` 切片，只对 ISO 格式成立：``2026/11/1`` 会变成
    ``2026-11-1``，与 ``2026-11-01`` 被当成两个桶，趋势图断裂而且不报错。
    """
    match = _TIME_RE.match((raw or "").replace("/", "-"))
    if not match:
        return None
    year, month, day = (int(part) for part in match.groups())
    try:
        stamp = datetime(year, month, day)
    except ValueError:
        return None
    return stamp.strftime("%Y-%m") if bucket == "month" else stamp.strftime("%Y-%m-%d")


def trend(path: str, time_column: str, value_column: str, bucket: str = "day") -> str:
    rows = read_rows(path)
    grouped: dict[str, list[float]] = defaultdict(list)
    skipped = 0
    for row in rows:
        value = _to_float(row.get(value_column, ""))
        if value is None:
            continue
        key = _bucket_key(row.get(time_column) or "", bucket)
        if key is None:
            skipped += 1
            continue
        grouped[key].append(value)
    if not grouped:
        return (
            f"没有可聚合的时间/数值（列 `{time_column}` 与 `{value_column}` 都未找到"
            "可解析的 YYYY-MM-DD 形态时间戳）。"
        )
    lines = [f"# 趋势：`{value_column}` 按 {bucket}", "| 时间 | n | 均值 | 最小 | 最大 |", "|---|---:|---:|---:|---:|"]
    for key in sorted(grouped):
        values = grouped[key]
        lines.append(f"| {key} | {len(values)} | {statistics.fmean(values):.6g} | {min(values):.6g} | {max(values):.6g} |")
    if skipped:
        lines.append(f"\n> 有 {skipped} 行时间无法解析，已跳过（列：`{time_column}`）。")
    return "\n".join(lines)
