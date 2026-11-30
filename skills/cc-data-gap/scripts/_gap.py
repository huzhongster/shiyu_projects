#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""``cc-data-gap`` 的内核：把三层元数据拼成「缺口清单」。

三层各管一件事，本模块**只做 join，不产生任何新判断**：

    采集层  conf/cc_collection_manifest.json   83 项清单，人工判定的 status / map / note
    实测层  conf/cc_data_availability.json     行数与首末时间，只由 availability_probe 刷新
    语义层  skills/_shared/cc_kpi.py           KPI 公式与就绪度，唯一的整值闸门

输出的一行"缺口"长这样::

    {'no': 59, 'cat': 'F', 'name': '开机/停机时刻与时长', 'pri': 'P0',
     'status': 'reserved', 'readiness': 'blocked',
     'reason': '表结构就绪，接线即通；在此之前 …',
     'action': '按 MES / PLC 事件 接入，频率 事件',
     'evidence': [{'key': 'influx.equipment_status', 'rows': 0, 'state': 'measurement_absent'}],
     'blocks': ['oee', 'oee.availability', 'downtime.total', 'downtime.mtbf', 'capacity.utilization'],
     'protocol': 'MES / PLC 事件', 'freq': '事件', 'unit': '-'}

``blocks`` 是"补上这一项能解锁哪些 KPI"——这是整份报告里唯一真正有决策价值的一列。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

_HERE = Path(__file__).resolve().parent
for _p in (_HERE.parents[1] / "_shared",):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cc_dict as cd       # noqa: E402
import cc_kpi as kp        # noqa: E402
import cc_manifest as mf   # noqa: E402

#: P0 最先补，数字越小越靠前
PRIORITY_RANK: Dict[str, int] = {"P0": 0, "P1": 1, "P2": 2}

#: 缺口严重度：blocked 的 P0 才是真正的"堵路石"
SEVERITY_LABEL: Dict[str, str] = {
    "blocked": "阻塞",
    "partial": "部分",
    "ready": "就绪",
}


# ---------------------------------------------------------------------------
# 单行构造
# ---------------------------------------------------------------------------
def _norm_unit(unit: Any) -> str:
    u = (unit or "").strip() if isinstance(unit, str) else ""
    return u or "未确认"


def _action(item: Dict[str, Any]) -> str:
    """把清单项的协议/频率/单位翻成一句"补的时候要做什么"。"""
    proto = str(item.get("proto") or "？").strip()
    freq = str(item.get("freq") or "？").strip()
    fields = item.get("fields") or []
    fl = "、".join(str(f) for f in fields[:3]) or "—"
    return f"按 {proto} 接入「{fl}」，频率 {freq}"


def evidence(item: Dict[str, Any]) -> List[Dict[str, Any]]:
    """把该项挂的 ``sources`` 翻成"现在到底有多少行"。"""
    out: List[Dict[str, Any]] = []
    av = kp.availability()
    for key in item.get("sources") or []:
        parts = str(key).split(".")
        node: Dict[str, Any] = {}
        if len(parts) == 2:
            kind, name = parts
            if kind == "influx":
                node = ((av.get("influx") or {}).get("measurements") or {}).get(name) or {}
            else:
                node = (((av.get(kind) or {}).get("tables")) or {}).get(name) or {}
        out.append({
            "key": key,
            "rows": node.get("rows"),
            "state": node.get("status") or ("未探测" if not node else "unknown"),
        })
    return out


def gap_row(no: int) -> Dict[str, Any]:
    """单项缺口详情。"""
    item = mf.require(no)
    st = mf.status_of(no)
    rd = mf.readiness_of(no)
    return {
        "no": int(no),
        "cat": item.get("cat"),
        "sub": item.get("sub"),
        "name": item.get("name"),
        "pri": item.get("pri"),
        "status": st,
        "readiness": rd,
        "severity": SEVERITY_LABEL.get(rd, rd),
        "reason": mf.note_of(no) or mf.status_zh(st),
        "action": _action(item),
        "protocol": item.get("proto"),
        "freq": item.get("freq"),
        "unit": _norm_unit(item.get("unit")),
        "fields": list(item.get("fields") or []),
        "computed": bool(item.get("computed")),
        "evidence": evidence(item),
        "blocks": kp.kpis_blocked_by(no),
        "score": (PRIORITY_RANK.get(str(item.get("pri") or "").upper(), 9), int(no)),
    }


# ---------------------------------------------------------------------------
# 筛选
# ---------------------------------------------------------------------------
def gap_rows(*, priority: Optional[str] = None, category: Optional[str] = None,
             status: Optional[str] = None, only_missing: bool = True,
             blocks_kpi: Optional[str] = None,
             limit: Optional[int] = None) -> List[Dict[str, Any]]:
    """缺口清单，按 (优先级, 序号) 排序。

    ``only_missing=True``（默认）只留 ``status != present`` 的项——present
    的项不是缺口，混进来只会稀释重点。
    """
    rows: List[Dict[str, Any]] = []
    pri = str(priority).upper() if priority else None
    cat = str(category).upper()[:1] if category else None
    st = str(status).lower() if status else None
    for item in mf.items():
        no = int(item.get("no") or 0)
        if only_missing and mf.status_of(no) == "present":
            continue
        if pri and str(item.get("pri") or "").upper() != pri:
            continue
        if cat and str(item.get("cat") or "").upper() != cat:
            continue
        if st and mf.status_of(no) != st:
            continue
        row = gap_row(no)
        if blocks_kpi and blocks_kpi not in row["blocks"]:
            continue
        rows.append(row)
    rows.sort(key=lambda r: r["score"])
    return rows[:limit] if limit else rows


def ready_items() -> List[int]:
    """已经有真实数据的项（报告里要给分母）。"""
    return [int(it["no"]) for it in mf.items() if mf.is_ready(int(it["no"]))]


# ---------------------------------------------------------------------------
# KPI 视角（最有用的一个）
# ---------------------------------------------------------------------------
def gaps_for_kpi(kpi_id: str) -> Dict[str, Any]:
    """某个 KPI 缺什么、补哪些清单项、按什么顺序补。

    返回::

        {"kpi": {...就绪度...},
         "requirements": [缺口行...],        # 只列未 ready 的
         "satisfied":    [已就绪的清单项],   # 给"已经有什么"用
         "unlock":       [字符串...],        # cc_kpi 给出的人话动作
         "blocking_components": {...}}       # 复合 KPI 时逐要素拆
    """
    st = kp.status(kpi_id)
    nos = kp.requires_of(kpi_id)
    req: List[Dict[str, Any]] = []
    done: List[Dict[str, Any]] = []
    for no in nos:
        if mf.readiness_of(no) == "ready":
            done.append({"no": no, "name": (mf.get(no) or {}).get("name"),
                         "status": mf.status_of(no)})
        else:
            req.append(gap_row(no))
    req.sort(key=lambda r: r["score"])
    comps = {cid: {"label": c["label"], "status": c["status"], "source": c["source"],
                   "missing": c["missing"]}
             for cid, c in (st.get("components") or {}).items()}
    return {
        "kpi": {
            "id": st["id"], "label": st["label"], "status": st["status"],
            "source": st["source"],
            "integer_output_allowed": st["integer_output_allowed"],
            "integer_output_reason": st["integer_output_reason"],
        },
        "requirements": req,
        "satisfied": done,
        "unlock": st["unlock"],
        "blocking_components": comps,
    }


def worst_first(kpi_ids: Optional[Sequence[str]] = None,
                limit: int = 10) -> List[Dict[str, Any]]:
    """"补哪几项能解锁最多 KPI"——按被阻塞的 KPI 数量倒排。"""
    rows = gap_rows(only_missing=True)
    for r in rows:
        r["blocking_count"] = len(r["blocks"])
    rows.sort(key=lambda r: (-r["blocking_count"], r["score"]))
    if kpi_ids:
        want = set(kpi_ids)
        rows = [r for r in rows if want & set(r["blocks"])] or rows
    return rows[:limit]


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------
def summary() -> Dict[str, Any]:
    """一份"当前到底有多少数据"的体检结论。"""
    s = mf.summary()
    rows = [gap_row(int(it["no"])) for it in mf.items()]
    blocked_p0 = [r["no"] for r in rows if r["pri"] == "P0" and r["readiness"] == "blocked"]
    top = worst_first(limit=5)
    kpi_status: Dict[str, int] = {"ready": 0, "partial": 0, "blocked": 0}
    for kid in kp.all_ids():
        kpi_status[kp.status(kid, with_components=False)["status"]] += 1
    return {
        "manifest": s,
        "kpi": kpi_status,
        "points": _point_stats(),
        "blocked_p0": sorted(blocked_p0),
        "top_gaps": [{"no": r["no"], "name": r["name"], "pri": r["pri"],
                      "blocks": len(r["blocks"])} for r in top],
        "stale_warning": kp.stale_warning(),
        "probed_at": (kp.availability().get("_meta") or {}).get("probed_at"),
    }


def _point_stats() -> Dict[str, Any]:
    """点位层面的可统计性（借用 ``cc_dict.guard``，口径与其它技能完全一致）。"""
    total = analyzable = skipped = 0
    reasons: Dict[str, int] = {}
    for pt in cd.iter_points():
        total += 1
        g = cd.guard(pt)
        if g.get("skip"):
            skipped += 1
            reasons[str(g.get("code"))] = reasons.get(str(g.get("code")), 0) + 1
        else:
            analyzable += 1
    return {"total": total, "analyzable": analyzable, "skipped": skipped,
            "skip_reasons": reasons}


def lint() -> List[str]:
    """清单结构自检（委托 ``cc_manifest.validate``）。"""
    return mf.validate()


def fmt_evidence(ev: Sequence[Dict[str, Any]]) -> str:
    """证据压成一行文本，供表格列用。"""
    if not ev:
        return "—"
    parts = []
    for e in ev:
        rows = e.get("rows")
        rtxt = "未探测" if rows is None else f"{rows} 行"
        parts.append(f"{e.get('key')}={rtxt}({e.get('state')})")
    return "；".join(parts)


def fmt_blocks(bl: Sequence[str]) -> str:
    return "、".join(bl) if bl else "—"


__all__ = [
    "PRIORITY_RANK", "SEVERITY_LABEL",
    "gap_row", "gap_rows", "ready_items",
    "gaps_for_kpi", "worst_first",
    "summary", "lint",
    "evidence", "fmt_evidence", "fmt_blocks",
]
