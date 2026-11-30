# -*- coding: utf-8 -*-
"""``cc-downtime`` 的公共内核：停机事件、分档、班次切分、MTBF/MTTR、六大损失。

设计前提（必须先读）：

1. **今天没有真实状态流。** 时序库里不存在 ``equipment_status`` measurement
   （不是"0 行"，是根本没建），所以停机只能从 ``PW_T_CYC`` 的长读数**推断**。
   因此所有结论都带 ``source="inferred"`` 与 ``confidence="low"``。
2. **推断的顺序不能变**：先裁冻结前缀 → 剔除 ``<= 0`` → **合并连续相同读数**
   → 才切长读数。反过来会把同一次停机数成 3~5 次，总时长翻倍。
3. **双源契约**：``source`` 只有两个合法值 ``inferred`` / ``mes``。MES 的
   状态流一接通，把配置里的 ``source_preference`` 改成 ``mes`` 即可，
   **不需要改任何代码**。
4. 单次停机时长 = 读数 − 中位循环时间（那个读数里含了一个"本来也要花"的循环）。
   这是 ``_cycle.stop_events()`` 的口径，本模块**直接复用**它，保证与
   ``cc-cycle-time`` 的数字逐字节一致（23 事件 / 14,777 s / 4.10 h）。
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_HERE = Path(__file__).resolve().parent
for _p in (_HERE.parents[1] / "_shared",
           _HERE.parents[1] / "cc-cycle-time" / "scripts",
           _HERE.parents[1] / "cc-data-quality" / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cc_dict as cd          # noqa: E402
import cc_kpi as kp           # noqa: E402
import _cycle                 # noqa: E402

TZ = timezone(timedelta(hours=8))

SOURCE_INFERRED = "inferred"
SOURCE_MES = "mes"
SOURCES = (SOURCE_INFERRED, SOURCE_MES)

#: 默认分档（conf/cc_thresholds.json 的 ``downtime.buckets`` 会覆盖它）
DEFAULT_BUCKETS: List[Dict[str, Any]] = [
    {"code": "long", "label": "长停（≥30 min）", "minSec": 1800, "maxSec": None,
     "loss": "fault", "counted": True},
    {"code": "mid", "label": "中停（5–30 min）", "minSec": 300, "maxSec": 1800,
     "loss": "fault", "counted": True},
    {"code": "short", "label": "短停（1–5 min）", "minSec": 60, "maxSec": 300,
     "loss": "micro_stop", "counted": True},
    {"code": "micro", "label": "瞬时（<1 min）", "minSec": 0, "maxSec": 60,
     "loss": "micro_stop", "counted": False},
]

#: 六大损失（编号沿用规范，不从 1 开始重排）
LOSS_DEFS: List[Dict[str, Any]] = [
    {"no": 1, "code": "fault", "name": "故障停机",
     "element": "availability", "quantified": True, "attributed": False},
    {"no": 2, "code": "setup", "name": "换模/调整",
     "element": "availability", "quantified": False, "attributed": False},
    {"no": 3, "code": "micro_stop", "name": "小停机/空转",
     "element": "availability", "quantified": True, "attributed": False},
    {"no": 4, "code": "speed", "name": "速度损失",
     "element": "performance", "quantified": False, "attributed": False},
    {"no": 5, "code": "scrap", "name": "废品/返工",
     "element": "quality", "quantified": False, "attributed": False},
    {"no": 6, "code": "startup", "name": "试产/启动损失",
     "element": "quality", "quantified": False, "attributed": False},
]


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
def dt_cfg() -> Dict[str, Any]:
    """``thresholds["downtime"]``；缺失时返回空字典，由调用方用默认值兜底。"""
    return cd.thresholds().get("downtime") or {}


def buckets() -> List[Dict[str, Any]]:
    b = dt_cfg().get("buckets")
    return [dict(x) for x in b] if isinstance(b, list) and b else [dict(x) for x in DEFAULT_BUCKETS]


def max_gap_sec() -> float:
    v = dt_cfg().get("max_gap_sec")
    return float(v) if v is not None else _cycle.DEFAULT_MAX_GAP_SEC


def source_preference() -> str:
    v = str(dt_cfg().get("source_preference") or SOURCE_INFERRED)
    return v if v in SOURCES else SOURCE_INFERRED


def min_event_sec() -> float:
    """低于这个时长的停机事件不计入总计。**默认 0**——因为要让总数与
    ``cc-cycle-time`` 的 ``stop_events()`` 完全一致（23 事件 / 14,777 s）；
    觉得瞬时停是噪声的，把它调到 60 再跑一次对比。"""
    v = dt_cfg().get("min_event_sec")
    return float(v) if v is not None else 0.0


def split_shift() -> bool:
    v = dt_cfg().get("shift_boundary_split")
    return True if v is None else bool(v)


# ---------------------------------------------------------------------------
# 数据源契约
# ---------------------------------------------------------------------------
def source_status() -> Dict[str, Dict[str, Any]]:
    """两个数据源各自能不能用。``mes`` 的可用性来自实测层快照，不靠猜。"""
    av = kp.availability() or {}
    node = ((av.get("influx") or {}).get("measurements") or {}).get("equipment_status") or {}
    rows = node.get("rows")
    mes_ok = bool(rows)
    return {
        SOURCE_INFERRED: {
            "available": True,
            "rows": (av.get("influx") or {}).get("bucket") and
                    (((av.get("influx") or {}).get("measurements") or {})
                     .get("equipment_ts") or {}).get("rows"),
            "label": "由 PW_T_CYC 长读数推断",
            "confidence": "low",
            "bias": "偏高（读数只能证明「机器有响应」，不能证明「机器在出件」）",
            "caveat": "循环读数 > 中位循环时间 × 1.5 反推停机，读数量化误差会漏掉很短的停",
        },
        SOURCE_MES: {
            "available": mes_ok,
            "rows": rows,
            "status": node.get("status") or "unknown",
            "label": "MES / SCADA 状态流（equipment_status）",
            "confidence": "high",
            "reason": None if mes_ok else (
                "时序库里不存在 equipment_status measurement（表未接线），"
                "补采集清单第 59 项后自动可用"),
        },
    }


# ---------------------------------------------------------------------------
# 分档
# ---------------------------------------------------------------------------
def classify(idle_sec: Optional[float]) -> Dict[str, Any]:
    """停机时长 → 分档。返回分档字典本身（含 ``code`` / ``label`` / ``loss``）。"""
    if idle_sec is None:
        return {"code": "unknown", "label": "未分档", "loss": "fault", "counted": False}
    s = float(idle_sec)
    for b in buckets():
        lo = b.get("minSec") or 0
        hi = b.get("maxSec")
        if s >= float(lo) and (hi is None or s < float(hi)):
            return b
    return {"code": "overflow", "label": "超出分档上限", "loss": "fault", "counted": True}


# ---------------------------------------------------------------------------
# 班次
# ---------------------------------------------------------------------------
def _shift_codes() -> Tuple[str, str]:
    w = cd.shift_windows() or {}
    ks = sorted(w.keys())
    if len(ks) >= 2:
        return ks[0], ks[1]
    return "A", "B"


def shift_label(code: str) -> str:
    w = cd.shift_windows() or {}
    return str((w.get(code) or {}).get("name") or code)


def shift_of(ms: int) -> str:
    """按本地小时判班次：08:00–20:00 = A（白班），其余 = B（夜班）。"""
    a, b = _shift_codes()
    h = datetime.fromtimestamp(int(ms) / 1000, TZ).hour
    return a if 8 <= h < 20 else b


def shift_spans(start_ms: int, end_ms: int) -> List[Tuple[str, float]]:
    """把 ``[start_ms, end_ms]`` 按 08:00 / 20:00 边界切开，返回 ``[(班次, 秒数)]``。

    跨班次的事件必须**按重叠时长比例**分到两个班，不能整段算给开工的那一班，
    否则夜班会被系统性地低估。
    """
    if end_ms <= start_ms:
        return [(shift_of(start_ms), 0.0)]
    out: List[Tuple[str, float]] = []
    cur = int(start_ms)
    guard = 0
    while cur < end_ms and guard < 256:
        guard += 1
        d = datetime.fromtimestamp(cur / 1000, TZ)
        code = shift_of(cur)
        # 下一个边界：今天 08:00 或 20:00 中第一个晚于 cur 的时刻；
        # 今天已经没有边界了（cur ≥ 20:00）就取**明天最早的边界**，
        # 这样夜班一段到底，不会被切成一小时一个碎片。
        cands = []
        for hh in (8, 20):
            bnd = d.replace(hour=hh, minute=0, second=0, microsecond=0)
            if bnd.timestamp() * 1000 > cur:
                cands.append(int(bnd.timestamp() * 1000))
        if cands:
            nxt = min(cands)
        else:
            nxt = int((d + timedelta(days=1)).replace(
                hour=8, minute=0, second=0, microsecond=0).timestamp() * 1000)
        seg_end = min(int(end_ms), nxt)
        out.append((code, max(0.0, (seg_end - cur) / 1000.0)))
        cur = seg_end
    return out


# ---------------------------------------------------------------------------
# 事件
# ---------------------------------------------------------------------------
def events(device: Optional[str] = None,
           start: Optional[str] = None, stop: Optional[str] = None, *,
           source: Optional[str] = None,
           ratio: Optional[float] = None,
           max_gap: Optional[float] = None,
           trim_freeze: bool = True,
           cl=None) -> Dict[str, Any]:
    """停机事件清单。``source`` 缺省取配置里的 ``source_preference``。

    返回::

        {source, sourceRequested, sourceFallback, device, param, events[], totals{},
         quality{}, medianCycleSec, capSec, prepare{}, sources{}}
    """
    src = str(source or source_preference())
    if src not in SOURCES:
        raise ValueError(f"source 只能是 {'/'.join(SOURCES)}，收到 {src!r}")
    st = source_status()
    fallback = None
    if src == SOURCE_MES and not st[SOURCE_MES]["available"]:
        fallback = st[SOURCE_MES]["reason"]
        src = SOURCE_INFERRED

    pt = _cycle.pick_device(device, cl=cl)
    dev = str(pt.get("deviceId"))
    par = _cycle.cycle_param()
    pairs, info = _cycle.load(dev, start, stop, trim_freeze=trim_freeze, cl=cl)
    gap = float(max_gap if max_gap is not None else max_gap_sec())

    raw = _cycle.stop_events(pairs, ratio=ratio, max_gap_sec=gap)
    med = raw.get("median") or 0.0
    floor = min_event_sec()

    evs: List[Dict[str, Any]] = []
    for i, e in enumerate(raw.get("events") or [], 1):
        idle = float(e.get("idleSec") or 0.0)
        if idle <= 0:
            continue
        b = classify(idle)
        spans = shift_spans(int(e["startMs"]), int(e["endMs"])) if split_shift() \
            else [(shift_of(int(e["startMs"])), idle)]
        total_span = sum(s for _, s in spans) or 1.0
        evs.append({
            "seq": i,
            "startMs": e["startMs"], "endMs": e["endMs"],
            "start": e["start"], "end": e["end"],
            "readSec": e["value"],
            "idleSec": idle,
            "idleText": _cycle.dur(idle),
            "ratioToMedian": e.get("ratioToMedian"),
            "samples": e.get("samples"),
            "bucket": b["code"], "bucketLabel": b["label"],
            "loss": b.get("loss") or "fault",
            "counted": idle >= floor,
            "bucketCounts": bool(b.get("counted", True)),
            "shift": shift_of(int(e["startMs"])),
            "shiftSplit": [{"shift": s, "sec": idle * (sec / total_span)}
                           for s, sec in spans if sec > 0],
            "reasonCode": None,
            "reasonLabel": "未归因（缺停机原因码，清单第 60 项）",
            "source": src,
            "confidence": "low" if src == SOURCE_INFERRED else "high",
            "note": "由长读数推断" if src == SOURCE_INFERRED else "MES 状态流",
        })
    evs.sort(key=lambda x: x["startMs"])

    counted = [e for e in evs if e["counted"]]
    by_bucket: Dict[str, Dict[str, Any]] = {}
    by_shift: Dict[str, Dict[str, Any]] = {}
    for e in counted:
        b = by_bucket.setdefault(e["bucket"], {"code": e["bucket"],
                                               "label": e["bucketLabel"],
                                               "count": 0, "sec": 0.0})
        b["count"] += 1
        b["sec"] += e["idleSec"]
        for sp in e["shiftSplit"]:
            s = by_shift.setdefault(sp["shift"],
                                    {"shift": sp["shift"],
                                     "label": shift_label(sp["shift"]),
                                     "count": 0, "sec": 0.0})
            s["sec"] += sp["sec"]
        by_shift.setdefault(e["shift"], {"shift": e["shift"],
                                         "label": shift_label(e["shift"]),
                                         "count": 0, "sec": 0.0})["count"] += 1

    total = sum(e["idleSec"] for e in counted)
    span_sec = ((pairs[-1][0] - pairs[0][0]) / 1000.0) if len(pairs) >= 2 else 0.0
    return {
        "source": src, "sourceRequested": str(source or source_preference()),
        "sourceFallback": fallback,
        "device": dev, "deviceName": pt.get("deviceName") or pt.get("name"),
        "param": par,
        "events": evs,
        "medianCycleSec": med, "capSec": raw.get("cap"),
        "maxGapSec": gap,
        "totals": {
            "count": len(counted), "allCount": len(evs),
            "seconds": total, "hours": total / 3600.0,
            "text": _cycle.dur(total),
            "byBucket": [by_bucket[k] for k in
                         sorted(by_bucket, key=lambda c: -by_bucket[c]["sec"])],
            "byShift": [by_shift[k] for k in sorted(by_shift)],
        },
        "quality": {
            "rawCount": len(raw.get("events") or []),
            "droppedZero": len(raw.get("events") or []) - len(evs),
            "belowFloor": len([e for e in evs if not e["counted"]]),
            "dedupedFrom": raw.get("sampleCount"),
            "cappedByRatio": raw.get("cap"),
            "windowSec": span_sec,
            "ratioNote": "长读数先按连续相同值合并，再按 bucket 切档；"
                         "合并前会虚增 2~3 倍事件数与总时长",
        },
        "prepare": info,
        "sources": st,
    }


# ---------------------------------------------------------------------------
# MTBF / MTTR
# ---------------------------------------------------------------------------
def mtbf(data: Dict[str, Any], *,
         min_bucket: str = "mid",
         windows_sec: Optional[float] = None) -> Dict[str, Any]:
    """``MTBF = 可运行时长 ÷ 停机次数``，``MTTR = 停机总时长 ÷ 停机次数``。

    只统计 ``bucket`` 不低于 ``min_bucket`` 的事件（默认排除瞬时停），
    因为推断层对 <1 min 的停基本没有分辨力。
    """
    order = [b["code"] for b in buckets()]
    floor_idx = order.index(min_bucket) if min_bucket in order else 0
    use = [e for e in data["events"]
           if e["counted"] and order.index(e["bucket"]) <= floor_idx]
    span = windows_sec
    if span is None:
        span = float((data.get("quality") or {}).get("windowSec") or 0.0)
    n = len(use)
    down = sum(e["idleSec"] for e in use)
    run = max(0.0, span - down)
    return {
        "ok": n > 0 and span > 0,
        "count": n,
        "downSec": down, "runSec": run, "windowSec": span,
        "mtbfSec": (run / n) if n else None,
        "mttrSec": (down / n) if n else None,
        "mtbfHours": (run / n / 3600.0) if n else None,
        "mttrMin": (down / n / 60.0) if n else None,
        "source": data["source"],
        "confidence": "low" if data["source"] == SOURCE_INFERRED else "high",
        "reason": ("无停机事件" if not n else
                   "事件数与非计划时长都是推断值；MTBF 的分子分母同源，"
                   "任何漏报都会同时缩短 MTBF 与 MTTR"),
        "status": kp.status("downtime.mtbf", with_components=False)["status"],
    }


# ---------------------------------------------------------------------------
# 产能影响
# ---------------------------------------------------------------------------
def impact(data: Dict[str, Any], *, takt: Optional[float] = None) -> Dict[str, Any]:
    """停机 → 损失模次。``损失模次 = Σ停机秒数 ÷ 中位循环时间``。

    ``takt`` 给了就用它（理论节拍），否则用中位循环时间——后者得到的
    "能出多少件"是**能力损失**，不是产量损失，措辞上必须区分。
    """
    med = takt if takt is not None else data.get("medianCycleSec")
    total = float((data.get("totals") or {}).get("seconds") or 0.0)
    lost = (total / med) if (med and med > 0) else None
    per_bucket = []
    for b in (data.get("totals") or {}).get("byBucket") or []:
        per_bucket.append({
            "code": b["code"], "label": b["label"], "count": b["count"],
            "sec": b["sec"],
            "lostCycles": (b["sec"] / med) if (med and med > 0) else None,
        })
    return {
        "basis": "takt" if takt is not None else "median_cycle",
        "basisSec": med,
        "downSec": total,
        "lostCycles": lost,
        "byBucket": per_bucket,
        "caveat": ("用中位循环时间折算的是「产能上限损失」，不是「少做了多少件」；"
                   "后者需要产量计数（清单第 58 项）"),
    }


# ---------------------------------------------------------------------------
# 六大损失树
# ---------------------------------------------------------------------------
def loss_tree(data: Dict[str, Any], *, takt: Optional[float] = None) -> Dict[str, Any]:
    """六大损失结构：哪几项**能算出量**、哪几项连量都算不出。"""
    counted = [e for e in data["events"] if e["counted"]]
    by_loss: Dict[str, float] = {}
    by_loss_cnt: Dict[str, int] = {}
    for e in counted:
        by_loss[e["loss"]] = by_loss.get(e["loss"], 0.0) + e["idleSec"]
        by_loss_cnt[e["loss"]] = by_loss_cnt.get(e["loss"], 0) + 1

    nodes = []
    for d in LOSS_DEFS:
        sec = by_loss.get(d["code"], 0.0)
        quantified = bool(d["quantified"]) and sec > 0
        nodes.append({
            "no": d["no"], "code": d["code"], "name": d["name"],
            "element": d["element"],
            "quantified": quantified,
            "attributed": bool(d["attributed"]),
            "sec": sec if quantified else None,
            "hours": (sec / 3600.0) if quantified else None,
            "text": _cycle.dur(sec) if quantified else "—",
            "count": by_loss_cnt.get(d["code"], 0) if quantified else None,
            "reason": (None if quantified else
                       ("无数据" if not d["quantified"] else "窗口内未出现该档事件")),
        })
    total_down = sum(by_loss.values())
    total_all = float((data.get("totals") or {}).get("seconds") or 0.0)
    return {
        "nodes": nodes,
        "quantifiedSec": total_down,
        "quantifiedHours": total_down / 3600.0,
        "unquantifiedCount": len([n for n in nodes if not n["quantified"]]),
        "attributedCount": len([n for n in nodes if n["attributed"]]),
        "totalDownSec": total_all,
        "coverage": (total_down / total_all) if total_all else None,
        "source": data["source"],
        "caveat": ("停机时长可分档，但**无法归因**：没有停机原因码（清单第 60 项），"
                   "所以「故障停机」与「小停机」只是时长档位，不是原因"),
    }


# ---------------------------------------------------------------------------
# 提示
# ---------------------------------------------------------------------------
def prep_note(info: Dict[str, Any], data: Dict[str, Any]) -> str:
    parts = [_cycle.prep_note(info)] if info else []
    t = data.get("totals") or {}
    parts.append(f"停机事件 {t.get('count')} 次，合计 {t.get('text')}"
                 f"（{float(t.get('seconds') or 0):.0f} s）")
    if data.get("source") == SOURCE_INFERRED:
        parts.append("数据源：推断值（无 equipment_status 状态流），置信度 low")
    if data.get("sourceFallback"):
        parts.append(f"⚠ 请求 mes 但不可用，已回落：{data['sourceFallback']}")
    return "；".join(p for p in parts if p)
