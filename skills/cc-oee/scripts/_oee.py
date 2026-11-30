# -*- coding: utf-8 -*-
"""``cc-oee`` 的公共内核：三要素就绪度、六大损失树、整值门禁。

**这个模块最重要的特征是它不干什么：它永远不算 OEE 整值。**

OEE = 可用率 × 性能率 × 合格率，三项里当前有两项（性能率、合格率）数据源根本不存在，
可用率也只有推断代理。在这种前提下给出一个"68.4 %"的数字，无论精度多高都是编造的。
所以本模块：

* 三要素各自给 ``status`` / ``source`` / ``missing``；
* 整值只在 ``cc_kpi.integer_allowed("oee")`` 放行时才计算，否则恒为 ``None``；
* 六大损失逐项标注 ``quantified``（能不能算出量）与 ``attributed``（知不知道为什么）。

门禁逻辑**只允许在** ``skills/_shared/cc_kpi`` 里定义一次，本模块只转发。
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

_HERE = Path(__file__).resolve().parent
for _p in (_HERE.parents[1] / "_shared",
           _HERE.parents[1] / "cc-cycle-time" / "scripts",
           _HERE.parents[1] / "cc-downtime" / "scripts",
           _HERE.parents[1] / "cc-data-quality" / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import cc_dict as cd          # noqa: E402
import cc_kpi as kp           # noqa: E402
import cc_stats as st         # noqa: E402
import _downtime as dtime     # noqa: E402

TZ = timezone(timedelta(hours=8))

ELEMENTS = tuple(kp.OEE_COMPONENTS)      # ("oee.availability","oee.performance","oee.quality")
ELEMENT_ORDER = {c: i for i, c in enumerate(ELEMENTS)}

#: 六大损失的 ``element`` 用的是短名（availability/performance/quality），
#: 需要映射回 KPI id 才能分组
ELEMENT_OF = {"availability": "oee.availability",
              "performance": "oee.performance",
              "quality": "oee.quality"}

#: 三要素各自"缺了什么就出不来"的一句话说明（用于前端与报告）
ELEMENT_NEEDS: Dict[str, str] = {
    "oee.availability": "需要设备状态流（开机/停机时刻，清单第 59 项）；当前只能用循环读数推断",
    "oee.performance": "需要产量计数与实际节拍（计划/实际产出，清单第 58 项）；当前完全没有",
    "oee.quality": "需要合格数/废品数（出入库或检验结果，清单第 54/58 项）；当前完全没有",
}


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
def cfg() -> Dict[str, Any]:
    """``thresholds["oee"]``；缺失时回落到 ``cycle_time.oee``（历史位置）。"""
    th = cd.thresholds()
    return th.get("oee") or (th.get("cycle_time") or {}).get("oee") or {}


def element_labels() -> Dict[str, str]:
    lab = cfg().get("element_labels") or {}
    base = {"oee.availability": "可用率", "oee.performance": "性能率", "oee.quality": "合格率"}
    base.update({k: v for k, v in lab.items() if isinstance(v, str)})
    return base


def value_digits() -> int:
    v = cfg().get("value_digits")
    return int(v) if v is not None else 1


# ---------------------------------------------------------------------------
# 门禁（唯一实现转发）
# ---------------------------------------------------------------------------
def integer_allowed(components: Optional[Dict[str, Dict[str, Any]]] = None):
    """转发到 ``cc_kpi.integer_allowed``。**不要在任何地方重新实现这段判断。**"""
    return kp.integer_allowed("oee", components)


# ---------------------------------------------------------------------------
# 单要素
# ---------------------------------------------------------------------------
def _element_row(comp_id: str, cs: Dict[str, Any], *, value: Any = None,
                 proxy_value: Any = None, note: Optional[str] = None) -> Dict[str, Any]:
    labels = element_labels()
    return {
        "id": comp_id,
        "name": labels.get(comp_id, comp_id),
        "status": cs.get("status"),
        "statusText": kp.status_zh(cs.get("status") or "blocked"),
        "source": cs.get("source"),
        "sourceText": {"measured": "实测", "proxy": "代理推断", "none": "无数据",
                       "mixed": "混合"}.get(cs.get("source"), cs.get("source")),
        "value": value,
        "proxyValue": proxy_value,
        "formula": cs.get("formula"),
        "needs": ELEMENT_NEEDS.get(comp_id),
        "have": list(cs.get("have") or []),
        "missing": list(cs.get("missing") or []),
        "unlock": list(cs.get("unlock") or []),
        "caveats": list(cs.get("caveats") or []),
        "note": note,
    }


# ---------------------------------------------------------------------------
# 主评估
# ---------------------------------------------------------------------------
def evaluate(device: Optional[str] = None,
             start: Optional[str] = None, stop: Optional[str] = None, *,
             source: Optional[str] = None,
             with_proxy: bool = True,
             cl=None) -> Dict[str, Any]:
    """OEE 的完整评估结果。

    返回::

        {oee{value, allowed, reason, text}, elements[], availability{...},
         lossTree, downtime{...}, window{...}, caveats[], staleWarning}
    """
    root = kp.status("oee", with_components=True)
    comps = root.get("components") or {}

    down = None
    avail = None
    if with_proxy:
        try:
            down = dtime.events(device, start, stop, source=source, cl=cl)
            win = float((down.get("quality") or {}).get("windowSec") or 0.0)
            down_sec = float((down.get("totals") or {}).get("seconds") or 0.0)
            if win > 0:
                avail = {
                    "value": st.safe_div(win - down_sec, win),
                    "runSec": win - down_sec,
                    "downSec": down_sec,
                    "windowSec": win,
                    "expr": f"1 − {down_sec:.0f}s ÷ {win:.0f}s",
                    "source": "proxy",
                    "confidence": "low" if down.get("source") == dtime.SOURCE_INFERRED else "high",
                    "note": "分母是「首个到最后一个有效读数」的跨度，不是 24 h；"
                            "把采集断档当停机或当运行都会让这个数失真",
                }
        except Exception as exc:                     # noqa: BLE001
            down = {"error": f"{type(exc).__name__}: {exc}"}
            avail = None

    allowed, reason = integer_allowed(comps)
    els: List[Dict[str, Any]] = []
    for cid in ELEMENTS:
        cs = comps.get(cid) or kp.status(cid, with_components=False)
        rows_value = None
        if cid == "oee.availability" and avail:
            rows_value = avail["value"] if avail.get("source") == "measured" else None
        els.append(_element_row(
            cid, cs,
            value=rows_value,
            proxy_value=(avail or {}).get("value") if cid == "oee.availability" else None,
            note=(avail or {}).get("note") if cid == "oee.availability" else
                 ("缺产量计数（清单第 58 项）" if cid == "oee.performance" else
                  "缺合格数/废品数（清单第 54/58 项）"),
        ))
    els.sort(key=lambda e: ELEMENT_ORDER.get(e["id"], 9))

    ready_n = len([e for e in els if e["status"] == "ready"])
    measured_n = len([e for e in els if e["source"] == "measured"])

    # 整值：只有在门禁放行时才计算。放行条件目前恒不满足。
    value = None
    if allowed and avail and avail.get("value") is not None:
        perf = next((e for e in els if e["id"] == "oee.performance"), {})
        qual = next((e for e in els if e["id"] == "oee.quality"), {})
        if perf.get("value") is not None and qual.get("value") is not None:
            value = 100.0 * float(avail["value"]) * float(perf["value"]) * float(qual["value"])

    oee = {
        "value": value,
        "text": "—（整值禁止输出）" if value is None else f"{value:.{value_digits()}f} %",
        "allowed": allowed,
        "reason": reason,
        "elementsReady": ready_n,
        "elementsMeasured": measured_n,
        "elementsTotal": len(els),
        "blockers": [f"{e['name']}：{e['missing'][0]}" for e in els
                     if e["status"] != "ready" and e["missing"]],
    }

    win = {"start": (down or {}).get("events") and down["events"][0]["start"],
           "stop": (down or {}).get("events") and down["events"][-1]["end"],
           "windowSec": (down or {}).get("quality", {}).get("windowSec"),
           "hours": ((down or {}).get("quality", {}).get("windowSec") or 0) / 3600.0}

    caveats = list(root.get("caveats") or [])
    caveats += [
        "三要素里性能率与合格率的数据源（产量/合格/废品）在时序库中完全不存在",
        "可用率的被动代理来自循环读数推断，只能说明「机器有响应」，不能说明「机器在出件」",
        "只有 2026-08-01 单日数据，任何同比/环比/周月趋势都没有依据",
        "PW_T_CYC 呈双峰（89.02 s / 100.72 s）且自相关 0.611–0.979，指标点估计的方差未量化",
    ]

    return {
        "oee": oee,
        "elements": els,
        "availability": avail,
        "lossTree": loss_tree(down) if down and down.get("events") is not None else None,
        "downtime": down,
        "window": win,
        "device": (down or {}).get("device"),
        "source": (down or {}).get("source"),
        "caveats": caveats,
        "staleWarning": root.get("stale_warning"),
    }


# ---------------------------------------------------------------------------
# 六大损失
# ---------------------------------------------------------------------------
def loss_tree(down: Optional[Dict[str, Any]] = None, *,
              takt: Optional[float] = None) -> Dict[str, Any]:
    """六大损失：按要素分组，逐项标 ``quantified`` / ``attributed``。"""
    if down is None:
        nodes = [{**{k: d[k] for k in ("no", "code", "name", "element")},
                  "quantified": False, "attributed": False,
                  "sec": None, "hours": None, "text": "—", "count": None,
                  "reason": "未加载停机数据"} for d in dtime.LOSS_DEFS]
        groups = [{"element": el, "name": element_labels().get(el, el),
                   "sec": None, "hours": None, "text": "—", "nodes": []}
                  for el in ELEMENTS]
        for n in nodes:
            n["element"] = ELEMENT_OF.get(n["element"], n["element"])
            next((g for g in groups if g["element"] == n["element"]),
                 groups[0])["nodes"].append(n)
        return {"ok": False, "nodes": nodes, "groups": groups,
                "quantifiedCount": 0, "attributedCount": 0,
                "quantifiedHours": 0.0, "coverage": None,
                "caveat": "未加载停机数据，六大损失全部不可量化"}

    raw = dtime.loss_tree(down, takt=takt)
    nodes = []
    for n in raw["nodes"]:
        el = ELEMENT_OF.get(n["element"], n["element"])
        el_name = element_labels().get(el, n["element"])
        nodes.append({**n, "element": el, "elementName": el_name})
    groups = []
    for el in ELEMENTS:
        gn = [n for n in nodes if n["element"] == el]
        sec = sum(n["sec"] for n in gn if n["sec"])
        groups.append({
            "element": el, "name": element_labels().get(el, el),
            "sec": sec, "hours": sec / 3600.0,
            "text": _dur(sec) if sec else "—",
            "nodes": gn,
        })
    return {
        "ok": True,
        "nodes": nodes,
        "groups": groups,
        "quantifiedCount": len([n for n in nodes if n["quantified"]]),
        "attributedCount": len([n for n in nodes if n["attributed"]]),
        "quantifiedHours": sum(n["hours"] for n in nodes if n["hours"]),
        "coverage": raw["coverage"],
        "source": raw["source"],
        "caveat": raw["caveat"],
    }


def _dur(sec: Optional[float]) -> str:
    if not sec:
        return "—"
    s = float(sec)
    if s < 60:
        return f"{s:.1f} s"
    if s < 3600:
        return f"{s / 60:.1f} min"
    return f"{s / 3600:.2f} h"


# ---------------------------------------------------------------------------
# 解锁计划
# ---------------------------------------------------------------------------
def unlock_plan() -> Dict[str, Any]:
    """按"解锁 OEE 的三要素"倒推需要补的采集项，按要素分组。"""
    comps = (kp.status("oee", with_components=True) or {}).get("components") or {}
    allowed, reason = integer_allowed(comps)
    rows = []
    for cid in ELEMENTS:
        cs = comps.get(cid) or {}
        rows.append({
            "id": cid,
            "name": element_labels().get(cid, cid),
            "status": cs.get("status"),
            "source": cs.get("source"),
            "needs": ELEMENT_NEEDS.get(cid),
            "missing": list(cs.get("missing") or []),
            "unlock": list(cs.get("unlock") or []),
        })
    return {
        "oeeAllowed": allowed,
        "reason": reason,
        "elements": rows,
        "order": [r["id"] for r in rows],
        "orderNote": "按 OEE 公式顺序（可用率 → 性能率 → 合格率），不是按「谁最缺」；"
                     "三者等价重要，任何一项不到位整值都不出",
        "note": "解锁顺序与「最小改动」无关：只要有一项 source != measured，"
                "整值就恒为禁止，不存在「先拼一个出来看看」这种中间态",
    }
