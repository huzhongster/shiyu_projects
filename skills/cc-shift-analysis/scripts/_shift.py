#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""班次分析内核：班次实例切分 / 覆盖率核算 / A-B 对比 / 结论闸门。

这个技能做什么、不做什么
------------------------
**做**：把一天（或几天）的数据切成**班次实例**，核算每个实例到底有多少可用
数据，再在同一设备的同一批点位上做 A 班 vs B 班的描述性对比，并明确回答
「这组差异能不能当结论」。

**不做**：不做「哪班干得好」的绩效判定。库里没有产量、没有不良数、没有停机
原因，A/B 差异只能说明"读数不同"，不能说明"哪班更好"。

四个必须先知道的事实
--------------------
1. **``shift`` 是 field，不是 tag**。它由 ``ts_common.resolve_shift()`` 按北京时间
   在入库时算好写进 field（08:00–20:00 → ``A``，其余 → ``B``）。2026-08-01 的
   ``PW_T_CYC`` 1597 行全部与「按 ``_time`` 重算」一致（0 例外），所以字段可信；
   但**别用 ``group(columns:["shift"])``**——它是 field，按 field 分组会把 176k
   行压成两行 ``_value`` 均值，毫无意义。
2. **夜班跨零点**。B 班是 20:00 → 次日 08:00。若按「日期 + 班次」分组，同一个
   日历里的两段 B（00:00–08:00 和 20:00–24:00）会被并成一组，而它们其实属于
   **两个不同的夜班**（前一夜的尾巴、当夜的开头）。所以实例必须按**班次开始时
   刻**编号，例如 ``B@07-31 20:00`` 与 ``B@08-01 20:00``。
3. **冻结前缀会把某个班次的样本吃光**。2026-08-01 的 ``PW_T_CYC`` 从 00:00:01
   到 09:41:06 全是 ``97.967415``，因此 ``B@07-31 20:00`` 整段可用样本为 **0**。
   覆盖率核算不是锦上添花，它是这个技能能不能说话的前提。
4. **一天的数据里，A/B 差异与时段漂移完全混淆**。``PW_T_CYC`` 当天全窗口 OLS
   斜率 −0.906 s/h、r² 0.903；A 班窗口在 08–20 点、可用的 B 窗口只在 20–24 点，
   两组样本的平均时刻相差十几个小时，光是漂移就能造出 10 s 级别的差值。所以
   必须做**混淆折算**（drift_confound_ratio），折算不过关就不许给差异结论。

结论闸门（三道，任何一道不过 → 只出观察性描述）
-----------------------------------------------
* **天数**：窗口内不同本地日期数 ≥ ``shift.min_days``（默认 3，本项目只有 1 天）。
* **样本**：两侧各自 ≥ ``shift.min_samples_per_shift``（默认 30）。
* **覆盖率**：参与对比的实例覆盖率 ≥ ``shift.min_coverage``（默认 0.5）。
* **混淆**：漂移折算量 / 实测差值 < ``shift.drift_confound_ratio``（默认 0.5）。

与其它技能的口径差异
--------------------
本技能一次加载设备的多个点位并做**设备级多点同裁**（``cc_prep.trim`` 的跨设备
/多点语义），因此 ``PW_T_CYC`` 的裁剪点是 10:01:07 而不是 ``cc-cycle-time``
单点口径的 09:47:01；引用循环时间中位数时务必注明是哪个口径
（多点同裁 n=993 / 94.32 s，单点 n=1009 / 94.24 s）。
"""

from __future__ import annotations

import bisect
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

_HERE = Path(__file__).resolve().parent
for _p in (_HERE.parents[1] / "_shared",
           _HERE.parents[1] / "cc-cycle-time" / "scripts",
           _HERE.parents[1] / "cc-data-quality" / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cc_db as db              # noqa: E402
import cc_dict as cd            # noqa: E402
import cc_prep                  # noqa: E402
import cc_stats as st           # noqa: E402

TZ = timezone(timedelta(hours=8))

SHIFT_SEC = 12 * 3600.0
#: 参与班次对比的 valueMode；constant / binary / discrete 在班次维度没有意义。
MEASURABLE_MODES = ("periodic_60s", "periodic_59s", "periodic_3s", "event_driven")


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
def cfg() -> Dict[str, Any]:
    return cd.thresholds().get("shift", {}) or {}


def min_days() -> int:
    return int(cfg().get("min_days") or 3)


def min_samples() -> int:
    return int(cfg().get("min_samples_per_shift") or 30)


def guard_min() -> int:
    return int(cfg().get("boundary_guard_min") or 30)


def cycle_diff_pct() -> float:
    return float(cfg().get("cycle_diff_pct") or 0.03)


def param_diff_sigma() -> float:
    return float(cfg().get("param_diff_sigma") or 2.0)


def min_coverage() -> float:
    return float(cfg().get("min_coverage") or 0.5)


def drift_confound_ratio() -> float:
    return float(cfg().get("drift_confound_ratio") or 0.5)


def drift_confound_r2() -> float:
    return float(cfg().get("drift_confound_r2") or 0.5)


def shift_defs() -> Dict[str, Dict[str, Any]]:
    """``{"A": {"start": "08:00", "end": "20:00", "name": "白班"}, ...}``"""
    out = {}
    for code, d in (cd.shift_windows() or {}).items():
        if code == "note" or not isinstance(d, dict):
            continue
        out[code] = {"start": d.get("start"), "end": d.get("end"),
                     "name": d.get("name") or code}
    return out


def cycle_param() -> str:
    return str((cd.thresholds().get("cycle_time") or {}).get("cycle_param")
               or "PW_T_CYC")


def idle_cap_ratio() -> float:
    return float((cd.thresholds().get("cycle_time") or {}).get("idle_cap_ratio")
                 or 1.5)


# ---------------------------------------------------------------------------
# 时间工具
# ---------------------------------------------------------------------------
def parse_ms(v: Any) -> int:
    """接受 RFC3339 字符串（``db.resolve_range`` 的返回值）或毫秒整数。"""
    if isinstance(v, bool):
        raise TypeError("时间参数不接受 bool")
    if isinstance(v, (int, float)):
        return int(v)
    s = str(v).strip().replace("Z", "+00:00")
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def local_dt(ms: int) -> datetime:
    """毫秒 → 北京时间 naive datetime。"""
    return datetime.fromtimestamp(ms / 1000.0, TZ).replace(tzinfo=None)


def to_ms(dt: datetime) -> int:
    return int(dt.replace(tzinfo=TZ).timestamp() * 1000)


def tf(ms: int) -> str:
    """``MM-DD HH:MM``"""
    return local_dt(ms).strftime("%m-%d %H:%M")


def tf_full(ms: int) -> str:
    """``YYYY-MM-DD HH:MM``"""
    return local_dt(ms).strftime("%Y-%m-%d %H:%M")


def dur(sec: float) -> str:
    if sec is None:
        return "—"
    if sec < 90:
        return f"{sec:.0f} s"
    if sec < 5400:
        return f"{sec / 60:.1f} min"
    return f"{sec / 3600:.2f} h"


def _hm(s: str) -> Tuple[int, int]:
    h, m = str(s).split(":")[:2]
    return int(h), int(m)


# ---------------------------------------------------------------------------
# 班次实例
# ---------------------------------------------------------------------------
def instances(start: Any, stop: Any, *, guard: Optional[int] = None
              ) -> List[Dict[str, Any]]:
    """按**班次开始时刻**枚举实例，并裁掉边界前后 ``guard`` 分钟。

    返回按 ``startMs`` 升序的列表，每项含::

        key / code / name / label / dateLabel
        startMs / endMs            班次窗口（未裁剪）
        anaStartMs / anaEndMs      去掉边界护栏后的分析窗口
        overlapSec                 与查询窗口的重叠时长
        coverage = overlapSec / 43200
    """
    g = (guard_min() if guard is None else int(guard)) * 60 * 1000
    s_ms, e_ms = parse_ms(start), parse_ms(stop)
    defs = shift_defs()
    if not defs:
        raise RuntimeError("conf/cc_thresholds.json 里没有班次定义（shift_windows 为空）")
    d0 = local_dt(s_ms).date() - timedelta(days=1)
    d1 = local_dt(e_ms).date() + timedelta(days=1)
    out: List[Dict[str, Any]] = []
    day = d0
    while day <= d1:
        for code, d in sorted(defs.items()):
            h, m = _hm(d["start"])
            ws = datetime(day.year, day.month, day.day, h, m)
            we = ws + timedelta(seconds=SHIFT_SEC)
            ws_ms, we_ms = to_ms(ws), to_ms(we)
            overlap = min(we_ms, e_ms) - max(ws_ms, s_ms)
            if overlap <= 0:
                continue
            ana_s = max(ws_ms, s_ms) + g
            ana_e = min(we_ms, e_ms) - g
            out.append({
                "key": f"{code}@{ws.strftime('%m-%d %H:%M')}",
                "code": code,
                "name": d.get("name") or code,
                "label": f"{ws.strftime('%m-%d %H:%M')} → {we.strftime('%m-%d %H:%M')}",
                "dateLabel": ws.strftime("%Y-%m-%d"),
                "startMs": ws_ms,
                "endMs": we_ms,
                "anaStartMs": ana_s,
                "anaEndMs": ana_e,
                "overlapSec": overlap / 1000.0,
                "fullSec": SHIFT_SEC,
                "coverage": overlap / (SHIFT_SEC * 1000.0),
            })
        day += timedelta(days=1)
    out.sort(key=lambda r: r["startMs"])
    return out


def instance_index(insts: Sequence[Dict[str, Any]]
                   ) -> Tuple[List[int], List[Tuple[int, int, str]]]:
    """构造 ``bisect`` 用的索引（分析窗口互不重叠）。"""
    wins = sorted((r["anaStartMs"], r["anaEndMs"], r["key"]) for r in insts
                  if r["anaEndMs"] > r["anaStartMs"])
    return [w[0] for w in wins], wins


def key_at(ts_ms: int, idx) -> Optional[str]:
    starts, wins = idx
    i = bisect.bisect_right(starts, ts_ms) - 1
    if i < 0:
        return None
    s, e, key = wins[i]
    return key if s <= ts_ms < e else None


def group_by_instance(pairs: Sequence[Tuple[int, float]], insts: Sequence[Dict[str, Any]]
                      ) -> Dict[str, List[Tuple[int, float]]]:
    idx = instance_index(insts)
    out: Dict[str, List[Tuple[int, float]]] = {}
    for ts, val in pairs:
        k = key_at(ts, idx)
        if k is not None:
            out.setdefault(k, []).append((ts, val))
    return out


def local_dates(pairs: Sequence[Tuple[int, float]]) -> List[str]:
    return sorted({local_dt(ts).strftime("%Y-%m-%d") for ts, _ in pairs})


# ---------------------------------------------------------------------------
# 数据加载
# ---------------------------------------------------------------------------
def preflight(enabled: bool = True) -> List[Dict[str, Any]]:
    """存储不变量前置检查；FAIL 直接抛 ``RuntimeError``。"""
    if not enabled:
        return []
    try:
        from invariant_check import ensure_invariants  # noqa: WPS433
    except Exception:                                 # noqa: BLE001
        return []
    return ensure_invariants()


def measurable_points(device: str, *, min_n: Optional[int] = None
                      ) -> List[Dict[str, Any]]:
    """该设备上值得做班次对比的点位（排除 constant / binary / discrete）。

    ``min_n`` 缺省取 ``shift.min_samples_per_shift``。序：先按 paramCode 排序，
    循环时间参数排最前。
    """
    floor = min_samples() if min_n is None else int(min_n)
    cp = cycle_param()
    out = []
    for p in cd.points_of_device(device) or []:
        if (p.get("valueMode") or "") not in MEASURABLE_MODES:
            continue
        cnt = int(((p.get("stats") or {}).get("count")) or 0)
        if cnt < floor:
            continue
        out.append(p)
    out.sort(key=lambda p: (p.get("paramCode") != cp, p.get("paramCode") or ""))
    return out


def cycle_devices() -> List[Dict[str, Any]]:
    return [p for p in cd.iter_points() if p.get("paramCode") == cycle_param()]


def pick_device(token: Optional[str]) -> Dict[str, Any]:
    """``--device`` 缺省时用唯一拥有循环点位的设备。"""
    cands = cycle_devices()
    if not cands:
        raise RuntimeError(f"点位字典里没有任何设备有 {cycle_param()} 点位")
    if not token:
        return cands[0]
    for p in cands:
        if p.get("deviceId") == token:
            return p
    dev = cd.resolve_device(token)
    if dev:
        for p in cands:
            if p.get("deviceId") == dev.get("deviceId"):
                return p
    raise RuntimeError(
        f"设备 {token} 没有 {cycle_param()} 点位；有该点位的设备："
        + ", ".join(sorted({p['deviceId'] for p in cands})))


def load(device: str, start: Any, stop: Any, *,
         params: Optional[Sequence[str]] = None,
         trim_freeze: bool = True,
         warmup: Optional[float] = None,
         cl=None) -> Tuple[Dict[Any, List[Tuple[int, float]]], Dict[str, Any]]:
    """取该设备多个点位的序列，并按需裁掉冻结前缀（多点同裁）。

    ``info`` 里额外记录**裁剪前**的数据首末时间（``rawFirstMs`` / ``rawLastMs``）：
    班次实例必须按原始窗口枚举，否则「整段落在冻结前缀里、可用样本为 0」的那个
    班次会在表里凭空消失。
    """
    with db._conn(cl) as c:
        s, e = db.resolve_range(c, start, stop)
        data = db.fetch_many(s, e, devices=[device], params=params, cl=c)
    info: Dict[str, Any] = {"trimmed": False}
    all_ts = [ts for pairs in data.values() for ts, _ in pairs]
    info["rawFirstMs"] = min(all_ts) if all_ts else None
    info["rawLastMs"] = max(all_ts) if all_ts else None
    info["rawSeries"] = len(data)
    if trim_freeze:
        data, trim_info = cc_prep.trim(data, warmup=warmup)
        info.update(trim_info)
        info["trimmed"] = bool(trim_info.get("trimmed"))
    return data, info


# ---------------------------------------------------------------------------
# 统计
# ---------------------------------------------------------------------------
def cap_of(pairs: Sequence[Tuple[int, float]], *, ratio: Optional[float] = None
           ) -> Optional[float]:
    """长读数阈值 = 正读数的中位数 × ``idle_cap_ratio``。"""
    pos = sorted(v for _, v in pairs if v is not None and v > 0)
    if not pos:
        return None
    r = idle_cap_ratio() if ratio is None else float(ratio)
    return st.percentile(pos, 50) * r


def stats_of(pairs: Sequence[Tuple[int, float]], *,
             positive_only: bool = False,
             cap: Optional[float] = None) -> Dict[str, Any]:
    """一组样本的描述统计；``cap`` 给出时把 ``> cap`` 的点标为长读数并剔除。"""
    raw = [(int(ts), float(v)) for ts, v in pairs if v is not None]
    n_raw = len(raw)
    zeros = 0
    if positive_only:
        kept = []
        for ts, v in raw:
            if v > 0:
                kept.append((ts, v))
            else:
                zeros += 1
        raw = kept
    longs = []
    if cap is not None:
        body = []
        for ts, v in raw:
            (longs if v > cap else body).append((ts, v))
        kept_pairs, raw = raw, body
    else:
        kept_pairs = raw
    vals = [v for _, v in raw]
    n = len(vals)
    out = {
        "n": n,
        "nRaw": n_raw,
        "nDroppedNonPositive": zeros,
        "nLong": len(longs),
        "longRatio": (len(longs) / n) if n else None,
        "mean": st.mean(vals) if n else None,
        "median": st.median(vals) if n else None,
        "std": st.stdev(vals) if n > 1 else None,
        "cv": st.cv(vals) if n > 1 else None,
        "min": min(vals) if n else None,
        "max": max(vals) if n else None,
        "p95": st.percentile(vals, 95) if n else None,
        "firstMs": min((ts for ts, _ in kept_pairs), default=None),
        "lastMs": max((ts for ts, _ in kept_pairs), default=None),
        "cap": cap,
    }
    out["spanSec"] = ((out["lastMs"] - out["firstMs"]) / 1000.0
                      if out["firstMs"] is not None and out["lastMs"] is not None
                      else None)
    out["intervalP50Sec"] = _interval_p50(kept_pairs)
    out["longestLongSec"] = max((v for _, v in longs), default=None)
    return out


def _interval_p50(pairs: Sequence[Tuple[int, float]]) -> Optional[float]:
    ts = sorted(ts for ts, _ in pairs)
    if len(ts) < 2:
        return None
    gaps = [(b - a) / 1000.0 for a, b in zip(ts, ts[1:]) if b > a]
    if not gaps:
        return None
    return st.percentile(gaps, 50)


def covered_sec(pairs: Sequence[Tuple[int, float]], *, max_gap_sec: float = 180.0
                ) -> float:
    """实际有数据覆盖的时长（相邻样本间隔 > ``max_gap_sec`` 视为断档）。"""
    ts = sorted(ts for ts, _ in pairs)
    if len(ts) < 2:
        return 0.0
    total = 0.0
    for a, b in zip(ts, ts[1:]):
        gap = (b - a) / 1000.0
        total += min(gap, max_gap_sec)
    return total


def per_instance(series: Dict[Any, List[Tuple[int, float]]],
                 insts: Sequence[Dict[str, Any]], *,
                 params: Optional[Sequence[str]] = None,
                 cycle_cap: Optional[float] = None) -> List[Dict[str, Any]]:
    """``[{param, instanceKey, ...stats}]``，每个点位 × 每个实例一行。"""
    cp = cycle_param()
    keys = [k for k in series if (params is None or k[1] in set(params))]
    keys.sort(key=lambda k: (k[1] != cp, k[0], k[1]))
    rows: List[Dict[str, Any]] = []
    for k in keys:
        dev, par = k[0], k[1]
        is_cycle = (par == cp)
        grouped = group_by_instance(series[k], insts)
        for inst in insts:
            pairs = grouped.get(inst["key"]) or []
            s = stats_of(pairs,
                         positive_only=is_cycle,
                         cap=(cycle_cap if is_cycle else None))
            s["coverSec"] = covered_sec(pairs)
            s["winSec"] = max(0.0, (inst["anaEndMs"] - inst["anaStartMs"]) / 1000.0)
            s["dataCoverage"] = (s["coverSec"] / s["winSec"]) if s["winSec"] else None
            rows.append({"device": dev, "param": par, "instanceKey": inst["key"],
                         "code": inst["code"], **s})
    return rows


# ---------------------------------------------------------------------------
# A / B 汇总与对比
# ---------------------------------------------------------------------------
def _weighted_median(pairs: Iterable[Tuple[float, float]]) -> Optional[float]:
    """``[(value, weight)]`` 的加权中位数（权重 = 样本数）。"""
    items = sorted((float(v), float(w)) for v, w in pairs
                   if v is not None and w and w > 0)
    total = sum(w for _, w in items)
    if not total:
        return None
    acc = 0.0
    for v, w in items:
        acc += w
        if acc >= total / 2.0:
            return v
    return items[-1][0]


def side(rows: Sequence[Dict[str, Any]], code: str) -> Dict[str, Any]:
    """把同一 ``code`` 的若干实例合并成一组（均值按样本量加权）。"""
    sel = [r for r in rows if r["code"] == code and r["n"]]
    n = sum(r["n"] for r in sel)
    if not n:
        return {"code": code, "n": 0, "instances": [r["instanceKey"] for r in sel],
                "nInstances": len(sel),
                "mean": None, "median": None, "std": None, "p95Max": None,
                "coverage": 0.0, "shiftCoverage": 0.0,
                "coverSec": 0.0, "winSec": 0.0,
                "firstMs": None, "lastMs": None}
    mean = sum((r["mean"] or 0.0) * r["n"] for r in sel) / n
    var = 0.0
    for r in sel:
        if r["std"] is not None:
            var += (r["n"] - 1) * (r["std"] ** 2)
        var += r["n"] * (((r["mean"] or 0.0) - mean) ** 2)
    std = (var / (n - 1)) ** 0.5 if n > 1 else None
    win = sum(r["winSec"] for r in sel)
    cover = sum(r["coverSec"] for r in sel)
    return {
        "code": code,
        "n": n,
        "instances": [r["instanceKey"] for r in sel],
        "nInstances": len(sel),
        "mean": mean,
        "median": _weighted_median((r["median"], r["n"]) for r in sel),
        "std": std,
        "p95Max": max((r["p95"] for r in sel if r["p95"] is not None), default=None),
        "coverage": (cover / win) if win else 0.0,
        "shiftCoverage": (win / (SHIFT_SEC * len(sel))) if sel else 0.0,
        "coverSec": cover,
        "winSec": win,
        "firstMs": min((r["firstMs"] for r in sel if r["firstMs"]), default=None),
        "lastMs": max((r["lastMs"] for r in sel if r["lastMs"]), default=None),
    }


def compare(a: Dict[str, Any], b: Dict[str, Any], *,
            pct_th: Optional[float] = None,
            sigma_th: Optional[float] = None,
            use_pct: bool = True) -> Dict[str, Any]:
    """A 组 vs B 组：差值、差值百分比、以合并标准差为单位的差异量。

    ``use_pct=False`` 时只看 σ（循环时间才用「3% 或 2σ」双阈值，其它点位没有
    可信的量纲与工艺公差，百分比差异没有判据意义）。
    """
    pct_th = cycle_diff_pct() if pct_th is None else float(pct_th)
    sigma_th = param_diff_sigma() if sigma_th is None else float(sigma_th)
    out = {"nA": a.get("n") or 0, "nB": b.get("n") or 0,
           "meanA": a.get("mean"), "meanB": b.get("mean"),
           "medianA": a.get("median"), "medianB": b.get("median"),
           "delta": None, "deltaPct": None, "deltaSigma": None,
           "pooledSigma": None, "flag": None, "reason": None,
           "pctThreshold": pct_th, "sigmaThreshold": sigma_th}
    if out["nA"] < 2 or out["nB"] < 2:
        out["reason"] = "一侧样本不足 2 个"
        return out
    sa, sb = a.get("std"), b.get("std")
    if sa is None or sb is None:
        out["reason"] = "一侧标准差不可用（样本全同）"
        return out
    pooled = (((out["nA"] - 1) * sa ** 2 + (out["nB"] - 1) * sb ** 2)
              / (out["nA"] + out["nB"] - 2)) ** 0.5
    delta = out["meanA"] - out["meanB"]
    out["delta"] = delta
    out["pooledSigma"] = pooled
    out["deltaPct"] = (delta / out["meanB"]) if out["meanB"] else None
    out["deltaSigma"] = (delta / pooled) if pooled else None
    hit_pct = (use_pct and out["deltaPct"] is not None
               and abs(out["deltaPct"]) >= pct_th)
    hit_sigma = out["deltaSigma"] is not None and abs(out["deltaSigma"]) >= sigma_th
    if hit_pct or hit_sigma:
        out["flag"] = "attention"
        parts = []
        if hit_pct:
            parts.append(f"差值 {out['deltaPct'] * 100:+.2f}% ≥ {pct_th * 100:.1f}%")
        if hit_sigma:
            parts.append(f"差异量 {out['deltaSigma']:+.2f}σ ≥ {sigma_th:.1f}σ")
        out["reason"] = "；".join(parts)
    else:
        out["flag"] = "ok"
        out["reason"] = (f"差值 {out['deltaPct'] * 100:+.2f}%、"
                         f"{out['deltaSigma']:+.2f}σ，均未达阈值"
                         if use_pct else
                         f"差异量 {out['deltaSigma']:+.2f}σ，未达 {sigma_th:.1f}σ")
    return out


def drift_confound(pairs: Sequence[Tuple[int, float]], a: Dict[str, Any],
                   b: Dict[str, Any], *, delta: Optional[float],
                   ratio: Optional[float] = None,
                   r2_min: Optional[float] = None,
                   cap: Optional[float] = None) -> Dict[str, Any]:
    """用全日 OLS 斜率折算「若纯由时段漂移造成，差值该有多大」。

    两侧样本的平均时刻之差 × 斜率 = 漂移能解释的差值；若它达到实测差值的
    ``ratio`` 以上，就判定混淆。

    两道前置条件，缺一不可：

    * ``cap`` 给出时先剔除长读数——停机累计值（实测最大 6610 s）会把 OLS 斜率
      彻底带偏（实测未剔除时斜率 +4.0 s/h / r²=0.002，剔除后 −0.9 s/h / r²=0.903）。
    * ``r²`` 必须 ≥ ``r2_min``，否则认定「没有可折算的漂移」，折算量按 0 处理；
      低 r² 的噪声斜率会算出几百个百分点的荒谬比例。
    """
    r = drift_confound_ratio() if ratio is None else float(ratio)
    r2m = drift_confound_r2() if r2_min is None else float(r2_min)
    used = [(ts, v) for ts, v in pairs
            if cap is None or (v is not None and v <= cap)]
    t = st.ols_trend([ts for ts, _ in used], [v for _, v in used])
    r2 = t.get("r2")
    out = {"slopePerHour": (t["slope"] * 3600.0 * 1000.0
                            if t.get("slope") is not None else None),
           "r2": r2, "r2Min": r2m, "n": len(used),
           "trendUsable": bool(r2 is not None and r2 >= r2m),
           "gapHours": None, "expectedDelta": None,
           "share": None, "confounded": None, "ratio": r,
           "note": None}
    if out["slopePerHour"] is None or delta is None:
        out["note"] = "斜率或差值不可用，未做混淆折算"
        return out
    fa, fb = a.get("firstMs"), b.get("firstMs")
    la, lb = a.get("lastMs"), b.get("lastMs")
    if None in (fa, fb, la, lb):
        out["note"] = "两侧时间边界不完整，未做混淆折算"
        return out
    mid_a = (fa + la) / 2.0
    mid_b = (fb + lb) / 2.0
    gap_h = (mid_a - mid_b) / 3600000.0
    out["gapHours"] = gap_h
    if not out["trendUsable"]:
        out["expectedDelta"] = 0.0
        out["share"] = 0.0
        out["confounded"] = False
        out["note"] = (f"全日线性趋势不显著（r²={r2:.3f} < {r2m:.2f}），"
                       "不构成漂移混淆，折算量记 0")
        return out
    exp = out["slopePerHour"] * gap_h
    out["expectedDelta"] = exp
    if delta:
        out["share"] = abs(exp) / abs(delta)
        out["confounded"] = out["share"] >= r
        out["note"] = (f"漂移折算 {exp:+.3f} s / 实测差值 {delta:+.3f} s = "
                       f"{out['share']:.0%}")
    else:
        out["note"] = "实测差值为 0，无法计算占比"
    return out


# ---------------------------------------------------------------------------
# 结论闸门
# ---------------------------------------------------------------------------
def gate(*, days: int, a: Dict[str, Any], b: Dict[str, Any],
         confound: Optional[Dict[str, Any]] = None,
         min_days_ov: Optional[int] = None) -> Dict[str, Any]:
    """四项闸门（天数/样本/覆盖率/漂移混淆）；任何一条不过都只能出观察性描述。

    ``min_days_ov`` 用于命令行显式降级（``--min-days``），不传则读配置。
    """
    md = int(min_days_ov) if min_days_ov else min_days()
    reasons: List[str] = []
    if days < md:
        reasons.append(f"数据只有 {days} 个本地日期，少于 min_days={md}"
                       "（一天的数据里班次与时段无法分离）")
    for label, side_ in (("A", a), ("B", b)):
        if (side_.get("n") or 0) < min_samples():
            reasons.append(f"{label} 班有效样本 {side_.get('n') or 0} < "
                           f"min_samples_per_shift={min_samples()}")
    if (a.get("shiftCoverage") or 0) < min_coverage():
        reasons.append(f"A 班窗口覆盖率 {a.get('shiftCoverage') or 0:.0%} < "
                       f"min_coverage={min_coverage():.0%}"
                       "（班次实例内可用于对比的时长不足）")
    if (b.get("shiftCoverage") or 0) < min_coverage():
        reasons.append(f"B 班窗口覆盖率 {b.get('shiftCoverage') or 0:.0%} < "
                       f"min_coverage={min_coverage():.0%}"
                       "（班次实例内可用于对比的时长不足）")
    if confound and confound.get("confounded"):
        reasons.append(f"时段漂移可解释 {confound['share']:.0%} 的差值"
                       f"（≥ {confound['ratio']:.0%}），班次效应与漂移混淆")
    conclusive = not reasons
    return {"conclusive": conclusive,
            "level": "conclusive" if conclusive else "observational",
            "reasons": reasons,
            "days": days,
            "minDays": md,
            "minSamples": min_samples(),
            "minCoverage": min_coverage()}


def gate_line(g: Dict[str, Any]) -> str:
    if g["conclusive"]:
        return "结论级别：可下结论（三道闸门与混淆折算均通过）"
    return "结论级别：仅观察性描述（" + "；".join(g["reasons"]) + "）"


# ---------------------------------------------------------------------------
# 说明文字
# ---------------------------------------------------------------------------
def prep_note(info: Dict[str, Any]) -> str:
    return cc_prep.note(info) if info else "未做冻结裁剪（--no-trim-freeze）。"


def instance_note(insts: Sequence[Dict[str, Any]]) -> str:
    if not insts:
        return "窗口内没有完整的班次实例。"
    parts = [f"{i['key']}（覆盖 {i['coverage']:.0%}）" for i in insts]
    return f"窗口内共 {len(insts)} 个班次实例：" + "、".join(parts)


def coverage_note(insts: Sequence[Dict[str, Any]],
                  rows: Sequence[Dict[str, Any]], *, param: str) -> str:
    sel = [r for r in rows if r["param"] == param]
    if not sel:
        return f"{param} 没有班次级样本。"
    empty = [r["instanceKey"] for r in sel if not r["n"]]
    low = [f"{r['instanceKey']} {r['dataCoverage']:.0%}"
           for r in sel if r["n"] and (r["dataCoverage"] or 0) < 0.8]
    bits = []
    if empty:
        bits.append("无样本：" + "、".join(empty))
    if low:
        bits.append("覆盖率偏低：" + "、".join(low))
    return f"{param} 班次级覆盖：" + ("；".join(bits) if bits else "各实例均充足")
