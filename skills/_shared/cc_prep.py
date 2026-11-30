#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""分析前的统一数据准备（冻结裁剪）。

为什么需要这一层
----------------
2026-08-01 的实测数据里，13 个压铸工艺点有 **10 个从 00:00:01 一直到
09:39–09:56 保持同一个值不变**（582 个样本 / 9.68 h），然后几乎同时开始刷新。
那是采集链路停摆，不是设备待机——同一天 3 s 采样率的两个蓄能器压力全程都在
变化，而 60 s 采样率的点位全部「冻结」到了同一秒。

（第 11 个恒定前缀 `RE_S_TRVP_I` 全天只有 820.5 / 820.25 两个取值，是切换点
设定值而不是冻结，已被 `min_distinct_after` 规则排除；同理
`SPINDLE_OVERRIDE` / `FEED_OVERRIDE` 恒为 100.0。判定只看「解冻后是否真的
又开始变化」，否则一条设定值序列会把裁剪点拖到 16:39，白丢 14 万样本。）

不裁掉这段会同时污染三件事：

1. **均值/中位数**：`PW_T_CYC` 全天中位数 97.97 s 就是那个冻结值本身，
   裁掉后真实中位数是 94.32 s；
2. **样本量**：冻结段占全天的 10%~37%，`n` 因此虚增 10%~61%
   （`PW_T_CYC` 1 597 → 993），直接抬高证据充分性；
3. **相关性**：两条序列在冻结期是一对常数，会贡献一大簇重复点，
   且解冻瞬间的阶跃会被当成强相关（曾把 `RE_S_I_A→PW_S_PRE` 从 0.05
   抬到 0.30）。

阈值来自 ``conf/cc_thresholds.json`` → ``data_quality.freeze``；
对应检查是 ``cc-data-quality`` 的 C13。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import cc_dict as cd                                            # noqa: E402
import cc_stats as st                                           # noqa: E402

DEFAULT_MIN_RUN_SEC = 1800.0
DEFAULT_WARMUP_SEC = 300.0


def freeze_cfg() -> Dict[str, Any]:
    """读取 ``data_quality.freeze`` 配置段。"""
    dq = (cd.thresholds() or {}).get("data_quality") or {}
    return dq.get("freeze") or {}


def min_run_sec(default: float = DEFAULT_MIN_RUN_SEC) -> float:
    v = freeze_cfg().get("min_run_sec")
    return float(v) if isinstance(v, (int, float)) else float(default)


def warmup_sec(default: float = DEFAULT_WARMUP_SEC) -> float:
    v = freeze_cfg().get("warmup_sec")
    return float(v) if isinstance(v, (int, float)) else float(default)


def min_distinct_after(default: int = 3) -> int:
    """解冻后至少要有几个不同取值，才认定那条序列是“冻结”而不是设定值。"""
    v = freeze_cfg().get("min_distinct_after")
    return int(v) if isinstance(v, (int, float)) else int(default)


def min_keep_ratio(default: float = 0.1) -> float:
    """裁剪后至少要剩下的样本比例，否则不裁（整段几乎恒定的序列）。"""
    v = freeze_cfg().get("min_keep_ratio")
    return float(v) if isinstance(v, (int, float)) else float(default)


def trim(series: Dict[Any, List[Tuple[int, float]]], *,
         warmup: Optional[float] = None,
         min_run: Optional[float] = None
         ) -> Tuple[Dict[Any, List[Tuple[int, float]]], Dict[str, Any]]:
    """裁掉冻结前缀（并跳过解冻后的 warmup 秒），返回 ``(series, 说明)``。"""
    return st.trim_frozen_series(
        series,
        min_run_sec=min_run_sec() if min_run is None else float(min_run),
        warmup_sec=warmup_sec() if warmup is None else float(warmup),
        min_distinct_after=min_distinct_after(),
        min_keep_ratio=min_keep_ratio(),
    )


def note(info: Dict[str, Any]) -> str:
    """把裁剪说明压成一句可以直接写进报告的话。"""
    if not info or not info.get("trimmed"):
        return "未发现冻结前缀，使用完整窗口。"
    import datetime as _dt

    def _t(ms: int) -> str:
        return _dt.datetime.utcfromtimestamp(ms / 1000 + 8 * 3600).strftime("%m-%d %H:%M:%S")

    worst = (info.get("series") or [{}])[0]
    cuts = info.get("cuts") or []
    if len(cuts) > 1:
        where = "、".join(f"{c.get('device')} → {_t(int(c['cutMs']))}" for c in cuts[:3])
        more = "" if len(cuts) <= 3 else f" 等 {len(cuts)} 台设备"
        msg = (f"已裁掉冻结前缀：{len(info.get('series') or [])} 条序列按设备分别裁剪"
               f"（{where}{more}，各含 {info.get('warmupSec', 0):.0f}s 解冻缓冲），"
               f"丢弃 {info.get('droppedSamples', 0)} 个样本")
    else:
        msg = (f"已裁掉冻结前缀：{len(info.get('series') or [])} 条序列冻结至 {_t(int(info['cutMs']))}"
               f"（含 {info.get('warmupSec', 0):.0f}s 解冻缓冲），丢弃 {info.get('droppedSamples', 0)} 个样本")
    msg += (f"；最长 {worst.get('key', ['?', '?'])[-1]} {worst.get('spanSec', 0) / 3600:.2f} h"
            f"（恒为 {worst.get('value')}）")
    skipped = info.get("skipped") or []
    if skipped:
        names = "/".join(str((s.get("key") or ["?", "?"])[-1]) for s in skipped[:3])
        more = "" if len(skipped) <= 3 else f" 等 {len(skipped)} 条"
        msg += f"；已跳过设定值序列（解冻后仍恒定）：{names}{more}"
    return msg


# 配置里没有 warmup_sec 时补一个默认值，方便运维直接改
def warmup_default() -> float:
    return DEFAULT_WARMUP_SEC
