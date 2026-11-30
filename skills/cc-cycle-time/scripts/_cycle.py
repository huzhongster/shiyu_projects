#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""循环时间（节拍）分析内核：分布 / 稳定性 / 漂移 / 停机事件 / OEE 就绪度。

这个技能做什么、不做什么
------------------------
**做**：把 ``PW_T_CYC``（11# 布勒压铸机循环时间读数）当成一条自参照的时长序列，
回答三类问题——「这一天的循环时间分布长什么样」「稳不稳」「有没有在漂」，
并把明显长于常态的读数解释成停机/待机事件、估算停机时长。

**不做**：不算真正的 OEE。``takt_time_s`` 为 null（理论节拍要 MES 提供），
没有 NG 计数与报警码，所以 Performance 与 Quality 都是 ``blocked``，
只有 Availability 能用「循环读数 > 0」做个**推断值**。所有输出必须带
「推断值 / 不可计算」标注，禁止写成一个 OEE 百分数。

三个必须先知道的实测陷阱
------------------------
1. **时长寄存器不是时刻寄存器**：停机时读数会继续累加，2026-08-01 实测
   中位数 94.39 s、最大值 **6610.23 s（≈110 min）**。这种量级必须是「停机期间
   又攒了一段时长」，不能当真有一模用了 110 min。所以先按
   ``idle_cap_ratio``（默认 1.5×中位数）把长读数切出去，剩下的才算节拍分布。
2. **同一个读数会被相邻多个样本重复上报**：采样间隔中位数 60 s，而循环时长
   ~94 s，于是同一个值常常连续出现 2–3 次。**直接求和会把停机时长算成两倍**
   （实测 48 个长读数只对应 23 次停机事件，求和 31 916 s，去重后 14 777 s）。
   所以事件一律先按「连续相同读数」合并。
3. **解冻瞬间会吐出 0 读数**：2026-08-01 09:42、09:43 各有一个 ``0.0``，
   那是采集链路恢复时的无效值，必须 ``> 0`` 过滤掉，否则最小值变成 0。

与其它技能的口径差异
--------------------
本技能只加载 ``PW_T_CYC`` 一条序列，冻结裁剪点由它自己决定（09:41 解冻
+ 300 s 缓冲 → 09:47），因此 n=1009、中位数 94.39 s。
``cc-rca`` / ``cc-anomaly-detection`` 同时加载 13 个工艺点，取设备级最大裁决点
（10:01），同样是 ``PW_T_CYC`` 但 n=993、中位数 94.32 s。
差别来自窗口起点，不是算法不一致——引用数字时务必说明是哪个口径。
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

_HERE = Path(__file__).resolve().parent
for _p in (_HERE.parents[1] / "_shared",
           _HERE.parents[1] / "cc-data-quality" / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cc_db as db              # noqa: E402
import cc_dict as cd            # noqa: E402
import cc_prep                  # noqa: E402
import cc_stats as st           # noqa: E402

TZ = timezone(timedelta(hours=8))

DEFAULT_MAX_GAP_SEC = 90.0


# ---------------------------------------------------------------------------
# 配置（阈值一律来自 conf/cc_thresholds.json，脚本里不硬编码）
# ---------------------------------------------------------------------------
def cfg() -> Dict[str, Any]:
    return cd.thresholds().get("cycle_time", {}) or {}


def cycle_param() -> str:
    return str(cfg().get("cycle_param") or "PW_T_CYC")


def takt_time_s() -> Optional[float]:
    v = cfg().get("takt_time_s")
    return float(v) if isinstance(v, (int, float)) else None


def idle_cap_ratio() -> float:
    return float(cfg().get("idle_cap_ratio") or 1.5)


def outlier_sigma() -> float:
    return float(cfg().get("outlier_sigma") or 3.0)


def min_cycles() -> int:
    v = cfg().get("min_cycles_per_window")
    return int(v) if isinstance(v, (int, float)) else 10


def stability_bands() -> Tuple[float, float, float]:
    s = cfg().get("stability") or {}
    return (float(s.get("cv_good") or 0.05),
            float(s.get("cv_warn") or 0.10),
            float(s.get("cv_bad") or 0.20))


def proxy_cfg() -> Dict[str, Any]:
    return cfg().get("proxy_availability") or {}


def oee_cfg() -> Dict[str, Any]:
    return cfg().get("oee") or {}


# ---------------------------------------------------------------------------
# 展示
# ---------------------------------------------------------------------------
def tf(ms: Optional[int]) -> str:
    """epoch ms → ``MM-DD HH:MM:SS``（UTC+8，只影响展示）。"""
    if ms is None:
        return "—"
    return datetime.fromtimestamp(int(ms) / 1000, TZ).strftime("%m-%d %H:%M:%S")


def tf_hm(ms: Optional[int]) -> str:
    if ms is None:
        return "—"
    return datetime.fromtimestamp(int(ms) / 1000, TZ).strftime("%H:%M")


def dur(sec: Optional[float]) -> str:
    """秒 → 人类可读时长。"""
    if sec is None:
        return "—"
    s = float(sec)
    if abs(s) < 90:
        return f"{s:.1f} s"
    if abs(s) < 5400:
        return f"{s / 60:.1f} min"
    return f"{s / 3600:.2f} h"


# ---------------------------------------------------------------------------
# 选设备 / 前置闸门
# ---------------------------------------------------------------------------
def cycle_devices() -> List[Dict[str, Any]]:
    """所有带循环时间点位的设备（本项目只有压铸机有）。"""
    par = cycle_param()
    return [p for p in cd.iter_points() if p.get("paramCode") == par]


def preflight(enabled: bool = True) -> List[Dict[str, Any]]:
    """统一前置闸门：存储不变量。FAIL 直接抛 ``RuntimeError``。"""
    if not enabled:
        return []
    try:
        from invariant_check import ensure_invariants  # noqa: WPS433
    except Exception:                                 # noqa: BLE001
        return []
    return ensure_invariants()


def pick_device(token: Optional[str], cl=None) -> Dict[str, Any]:
    """``--device`` 缺省时用唯一拥有循环点位的设备。"""
    cands = cycle_devices()
    if not cands:
        raise RuntimeError(f"点位字典里没有任何设备的 paramCode == {cycle_param()}")
    if not token:
        return cands[0]
    for p in cands:
        if p.get("deviceId") == token:
            return p
    dev = cd.resolve_device(token)
    if dev and any(p.get("deviceId") == dev.get("deviceId") for p in cands):
        raise RuntimeError(
            f"设备 {dev.get('deviceId')} 没有 {cycle_param()} 点位；"
            f"有循环时间点位的设备：{', '.join(p['deviceId'] for p in cands)}")
    raise RuntimeError(f"未找到带 {cycle_param()} 的设备：{token}")


# ---------------------------------------------------------------------------
# 取数 + 裁剪
# ---------------------------------------------------------------------------
def load(device: str, start: Optional[str] = None, stop: Optional[str] = None, *,
         trim_freeze: bool = True, warmup: Optional[float] = None,
         cl=None) -> Tuple[List[Tuple[int, float]], Dict[str, Any]]:
    """取循环时间读数 → 冻结裁剪 → 剔除 ``<= 0`` 的无效读数。

    返回 ``(pairs, info)``；``info`` 里含 ``freeze`` / ``droppedNonPositive``
    / ``zeroReadings`` 等字段，交给输出层拼"数据准备"提示。
    """
    par = cycle_param()
    raw = db.fetch_one(device, par, start, stop, cl=cl)
    info: Dict[str, Any] = {"param": par, "rawSamples": len(raw),
                            "freeze": {}, "zeroReadings": [],
                            "droppedNonPositive": 0}
    if not raw:
        return [], info
    pairs = raw
    if trim_freeze:
        trimmed, finfo = cc_prep.trim({(device, par): raw}, warmup=warmup)
        pairs = trimmed.get((device, par), []) or []
        info["freeze"] = finfo or {}
    good = [(t, v) for t, v in pairs if v is not None and v > 0]
    zeros = [(t, v) for t, v in pairs if v is not None and v <= 0]
    info["droppedNonPositive"] = len(zeros)
    info["zeroReadings"] = [{"ms": t, "value": v} for t, v in zeros[:10]]
    info["keptSamples"] = len(good)
    return good, info


# ---------------------------------------------------------------------------
# 连续相同读数合并（一次物理循环在相邻多个样本里重复上报）
# ---------------------------------------------------------------------------
def holds(pairs: Sequence[Tuple[int, float]], *,
          max_gap_sec: float = DEFAULT_MAX_GAP_SEC) -> List[Dict[str, Any]]:
    """把「连续相同读数」合并成一段持有区间。

    返回 ``[{startMs, endMs, value, n, spanSec}]``。时间断层超过
    ``max_gap_sec`` 时视为两次独立读数（哪怕值相同），避免把相距数小时的
    两个巧合相同值粘在一起。
    """
    out: List[Dict[str, Any]] = []
    gap_ms = int(max_gap_sec * 1000)
    for t, v in pairs:
        if out and out[-1]["value"] == v and (t - out[-1]["endMs"]) <= gap_ms:
            out[-1]["endMs"] = t
            out[-1]["n"] += 1
            continue
        out.append({"startMs": t, "endMs": t, "value": v, "n": 1})
    for h in out:
        h["spanSec"] = (h["endMs"] - h["startMs"]) / 1000.0
    return out


# ---------------------------------------------------------------------------
# 分布 / 稳定性
# ---------------------------------------------------------------------------
def split(pairs: Sequence[Tuple[int, float]], *,
          ratio: Optional[float] = None) -> Dict[str, Any]:
    """按 ``idle_cap_ratio`` 把"正常循环读数"与"长读数（停机累计）"分开。

    ``medianForCap`` 用**全量**中位数算，避免被长读数拉偏后阈值漂移。
    """
    r = float(ratio if ratio is not None else idle_cap_ratio())
    vals = [v for _, v in pairs]
    if not vals:
        return {"medianForCap": None, "cap": None, "normal": [], "long": []}
    med = st.percentile(vals, 50)
    cap = (med or 0.0) * r
    normal = [v for v in vals if v <= cap]
    long_vals = [v for v in vals if v > cap]
    return {"medianForCap": med, "cap": cap, "capRatio": r,
            "normal": normal, "long": long_vals}


def distribution(pairs: Sequence[Tuple[int, float]], *,
                 ratio: Optional[float] = None) -> Dict[str, Any]:
    """一轮完整分布统计：全量 + 剔除长读数后的稳健口径。"""
    sp = split(pairs, ratio=ratio)
    normal = sp["normal"]
    out: Dict[str, Any] = {
        "capRatio": sp["capRatio"], "cap": sp["cap"],
        "medianForCap": sp["medianForCap"],
        "n": len(pairs), "nNormal": len(normal), "nLong": len(sp["long"]),
        "longRatio": (len(sp["long"]) / len(pairs)) if pairs else None,
        "total": st.summary([v for _, v in pairs]),
        "robust": st.summary(normal),
        "quantiles": {},
    }
    for p in (5, 25, 50, 75, 90, 95, 99):
        out["quantiles"][f"p{p:02d}"] = st.percentile(normal, p)
    grade, label = stability_grade(out["robust"].get("cv"))
    out["stability"] = {"grade": grade, "label": label,
                        "cv": out["robust"].get("cv")}
    return out


def stability_grade(cv: Optional[float],
                    bands: Optional[Tuple[float, float, float]] = None
                    ) -> Tuple[str, str]:
    """变异系数 → (等级, 中文说明)。等级 GOOD/WARN/BAD/UNSTABLE/UNKNOWN。"""
    if cv is None:
        return "UNKNOWN", "样本不足，无法判定稳定性"
    good, warn, bad = bands or stability_bands()
    if cv <= good:
        return "GOOD", f"稳定（cv={cv:.3f} ≤ {good}）"
    if cv <= warn:
        return "WARN", f"轻微波动（{good} < cv={cv:.3f} ≤ {warn}）"
    if cv <= bad:
        return "BAD", f"明显不稳（{warn} < cv={cv:.3f} ≤ {bad}）"
    return "UNSTABLE", f"过程失控（cv={cv:.3f} > {bad}）"


# ---------------------------------------------------------------------------
# 小时聚合 + 漂移
# ---------------------------------------------------------------------------
def hourly(pairs: Sequence[Tuple[int, float]], *,
           ratio: Optional[float] = None) -> List[Dict[str, Any]]:
    """按自然小时聚合；中位数/p95 只用剔除长读数后的值，长读数单独计数。"""
    sp = split(pairs, ratio=ratio)
    cap = sp["cap"]
    buckets: Dict[int, Dict[str, List[float]]] = {}
    for t, v in pairs:
        h = int(t // 3600000)
        b = buckets.setdefault(h, {"normal": [], "long": []})
        (b["normal"] if (cap is not None and v <= cap) else b["long"]).append(v)
    rows: List[Dict[str, Any]] = []
    for h in sorted(buckets):
        b = buckets[h]
        med = st.percentile(b["normal"], 50) if b["normal"] else None
        rows.append({
            "hourStartMs": h * 3600000,
            "hour": tf_hm(h * 3600000),
            "n": len(b["normal"]) + len(b["long"]),
            "nNormal": len(b["normal"]),
            "nLong": len(b["long"]),
            "median": med,
            "p95": st.percentile(b["normal"], 95) if b["normal"] else None,
            "max": max(b["normal"] + b["long"]) if (b["normal"] or b["long"]) else None,
            "enough": len(b["normal"]) >= min_cycles(),
        })
    return rows


def hourly_drift(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """小时中位数序列的线性趋势 + 漂移判定。"""
    use = [r for r in rows if r.get("median") is not None and r.get("enough")]
    if len(use) < 3:
        return {"ok": False, "reason": f"可用小时数 {len(use)} < 3，不做趋势判定"}
    xs = list(range(len(use)))
    ys = [float(r["median"]) for r in use]
    trend = st.ols_trend(xs, ys)
    drift = st.drift(xs, ys)
    out = {"ok": True, "hours": len(use), "trend": trend, "drift": drift,
           "firstHour": use[0]["hour"], "lastHour": use[-1]["hour"],
           "firstMedian": ys[0], "lastMedian": ys[-1],
           "slopePerHour": trend.get("slope"),
           "r2": trend.get("r2"),
           "totalChange": trend.get("total_change"),
           "pctChange": trend.get("pct_change")}
    return out


# ---------------------------------------------------------------------------
# 停机事件
# ---------------------------------------------------------------------------
def stop_events(pairs: Sequence[Tuple[int, float]], *,
                ratio: Optional[float] = None,
                max_gap_sec: float = DEFAULT_MAX_GAP_SEC) -> Dict[str, Any]:
    """长读数 → 停机/待机事件（已按连续相同读数去重）。

    单次停机时长估算 = 读数 − 中位循环时间（读数里含了一个"本来也要花"的循环）。
    返回 ``{events, totalIdleSec, eventCount, sampleCount, median, cap}``。
    """
    sp = split(pairs, ratio=ratio)
    med, cap = sp["medianForCap"], sp["cap"]
    if med is None:
        return {"events": [], "totalIdleSec": 0.0, "eventCount": 0,
                "sampleCount": 0, "median": None, "cap": None}
    long_pairs = [(t, v) for t, v in pairs if v > cap]
    merged = holds(long_pairs, max_gap_sec=max_gap_sec)
    events = []
    for h in merged:
        idle = max(0.0, float(h["value"]) - med)
        events.append({
            "startMs": h["startMs"], "endMs": h["endMs"],
            "start": tf(h["startMs"]), "end": tf(h["endMs"]),
            "value": h["value"], "samples": h["n"],
            "idleSec": idle, "idleText": dur(idle),
            "ratioToMedian": (h["value"] / med) if med else None,
        })
    events.sort(key=lambda e: e["startMs"])
    total = sum(e["idleSec"] for e in events)
    return {"events": events, "totalIdleSec": total, "eventCount": len(events),
            "sampleCount": len(long_pairs), "median": med, "cap": cap,
            "maxEventSec": max((e["idleSec"] for e in events), default=0.0)}


# ---------------------------------------------------------------------------
# 可用率代理 + OEE 就绪度
# ---------------------------------------------------------------------------
def availability_proxy(pairs: Sequence[Tuple[int, float]], *,
                       stops: Optional[Dict[str, Any]] = None,
                       ratio: Optional[float] = None) -> Dict[str, Any]:
    """用「循环读数 > 0 覆盖的时段 − 停机估算」反推可用率（**推断值**）。"""
    if not pairs:
        return {"ok": False, "reason": "无有效读数"}
    span_sec = (pairs[-1][0] - pairs[0][0]) / 1000.0
    if span_sec <= 0:
        return {"ok": False, "reason": "读数跨度 ≤ 0"}
    ev = stops if stops is not None else stop_events(pairs, ratio=ratio)
    stop_sec = float(ev.get("totalIdleSec") or 0.0)
    run_sec = max(0.0, span_sec - stop_sec)
    p = proxy_cfg()
    return {
        "ok": True,
        "windowsSec": span_sec,
        "stopSec": stop_sec,
        "runSec": run_sec,
        "availability": (run_sec / span_sec) if span_sec else None,
        "samples": len(pairs),
        "avgGapSec": span_sec / max(1, len(pairs) - 1),
        "expr": p.get("expr") or "PW_T_CYC > 0",
        "label": p.get("label") or "推断值，非真实状态流",
        "note": p.get("note") or "",
    }


def oee_readiness() -> List[Dict[str, Any]]:
    """OEE 三要素就绪度（直接读配置，配置里写的就是实测结论）。"""
    rd = (oee_cfg().get("readiness") or {})
    names = {"availability": "可用率 Availability",
             "performance": "性能 Performance",
             "quality": "质量 Quality"}
    rows = []
    for key in ("availability", "performance", "quality"):
        item = rd.get(key) or {}
        rows.append({
            "element": key,
            "name": names[key],
            "source": oee_cfg().get(f"{key}_source"),
            "state": item.get("state") or "unknown",
            "have": item.get("have") or "—",
            "missing": item.get("missing") or "—",
        })
    return rows


def oee_blockers() -> List[str]:
    """为什么算不出 OEE：把 blocked 的要素翻译成一句话。"""
    out = []
    tt = takt_time_s()
    if tt is None:
        out.append("理论节拍 takt_time_s 未提供（MES 工艺主数据）→ 性能不可算，"
                   "OEE 整值不可算，只能给循环时间代理")
    if (oee_cfg().get("quality_source") in (None, "")):
        out.append("无 NG/不良计数与报警码（equipment_alarm 0 行）→ 质量不可算")
    if (oee_cfg().get("availability_source") == "proxy"):
        out.append("无设备状态流（equipment_status 0 行）→ 可用率只有推断值，"
                   "短暂停机若未产生循环读数会被漏掉")
    return out


# ---------------------------------------------------------------------------
# 中文提示
# ---------------------------------------------------------------------------
def prep_note(info: Dict[str, Any]) -> str:
    """「数据准备」一行：裁了什么、丢了什么、为什么。"""
    parts = [f"原始读数 {info.get('rawSamples', 0)} 个"]
    if info.get("freeze"):
        parts.append(cc_prep.note(info["freeze"]))
    if info.get("droppedNonPositive"):
        zs = "、".join(f"{tf(z['ms'])}={z['value']:g}"
                       for z in info.get("zeroReadings") or [])
        parts.append(f"剔除 {info['droppedNonPositive']} 个 ≤0 的无效读数"
                     f"（解冻瞬间，{zs or '—'}）")
    return "；".join(p for p in parts if p)


def dist_note(d: Dict[str, Any]) -> str:
    """分布 + 稳定性一句话结论。"""
    rb = d.get("robust") or {}
    stb = d.get("stability") or {}
    return (f"剔除长读数后中位数 {rb.get('median'):.2f} s、p95 {rb.get('p95'):.2f} s、"
            f"cv {rb.get('cv'):.3f} → {stb.get('label')}"
            if rb.get("median") is not None else "有效样本不足，不做分布统计")


def stop_note(ev: Dict[str, Any]) -> str:
    if not ev.get("eventCount"):
        return "没有长读数，未发现停机事件"
    return (f"{ev['eventCount']} 次停机事件（{ev['sampleCount']} 个长读数，"
            f"已按连续相同读数去重），累计停机约 {dur(ev['totalIdleSec'])}，"
            f"最长一次 {dur(ev['maxEventSec'])}")
