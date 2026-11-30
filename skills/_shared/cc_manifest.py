#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据采集清单的机器可读层（``conf/cc_collection_manifest.json``）。

为什么需要这个模块
------------------
``docs/长城精工压铸工厂_AI预测性维护_数据采集清单.md`` 是 83 项、10 大类的表格。
人和模型读 Markdown 表格没问题，**代码读不了**——于是每个技能都各自手写一遍
「哪个点位属于清单第几项」「这项到底有没有」，口径很快就不一致。

本模块把那张表变成 JSON，并给出一层薄薄的查询 API。**它刻意不连数据库**：
清单里的 ``status`` / ``map`` / ``note`` 是人工判定结果，实测行数在
``conf/cc_data_availability.json``（由 ``cc-data-gap`` 的
``availability_probe.py`` 刷新），KPI 就绪度在 ``cc_kpi``。三层各管一件事。

状态词表
--------
``present`` 有真实可变数据 · ``partial`` 有代理但语义不全 ·
``derived`` 可由现有数据算出 · ``reserved`` 表已建 0 行 · ``absent`` 完全没有

转成就绪度时：``present`` / ``derived`` → ``ready``；``partial`` → ``partial``；
``reserved`` / ``absent`` → ``blocked``。

用法::

    import cc_manifest as mf
    mf.status_of(45)                  # 'present'
    mf.by_category("F")               # F 类 8 项
    mf.by_priority("P0")              # 所有 P0
    mf.summary()["byStatus"]          # {'present': 6, 'absent': 55, ...}
    mf.for_kpi("oee")                 # 阻塞 OEE 的清单项（委托 cc_kpi）
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import cc_paths  # noqa: E402

#: 清单里允许出现的状态值（顺序即「从好到坏」）
STATUSES: tuple = ("present", "derived", "partial", "reserved", "absent")

#: 状态 → 就绪度。``partial`` 单独一档，不能被当成 ready。
STATUS_TO_READINESS: Dict[str, str] = {
    "present": "ready",
    "derived": "ready",
    "partial": "partial",
    "reserved": "blocked",
    "absent": "blocked",
}

#: 就绪度的严重度排序：数值越小越差，聚合时取 min。
READINESS_RANK: Dict[str, int] = {"blocked": 0, "partial": 1, "ready": 2}

#: 优先级顺序
PRIORITIES: tuple = ("P0", "P1", "P2")

_CACHE: Dict[str, Any] = {}


# ---------------------------------------------------------------------------
# 读取
# ---------------------------------------------------------------------------
def path() -> Path:
    return cc_paths.paths().collection_manifest


def load(refresh: bool = False) -> Dict[str, Any]:
    """读取整份清单。文件不存在时返回空骨架（不抛异常，供 lint 报错用）。"""
    if not refresh and "manifest" in _CACHE:
        return _CACHE["manifest"]
    p = path()
    if not p.exists():
        data: Dict[str, Any] = {"_meta": {}, "categories": {}, "items": []}
    else:
        data = json.loads(p.read_text(encoding="utf-8"))
    _CACHE["manifest"] = data
    return data


def clear_cache() -> None:
    _CACHE.clear()


def meta() -> Dict[str, Any]:
    return dict(load().get("_meta") or {})


def categories() -> Dict[str, str]:
    return dict(load().get("categories") or {})


def items() -> List[Dict[str, Any]]:
    return list(load().get("items") or [])


def get(no: int) -> Optional[Dict[str, Any]]:
    """按清单序号取一项；不存在返回 ``None``。"""
    for it in items():
        if int(it.get("no") or 0) == int(no):
            return it
    return None


def require(no: int) -> Dict[str, Any]:
    it = get(no)
    if it is None:
        raise KeyError(f"采集清单里没有第 {no} 项（共 {len(items())} 项）")
    return it


# ---------------------------------------------------------------------------
# 查询
# ---------------------------------------------------------------------------
def by_category(cat: Optional[str] = None) -> Any:
    """``cat`` 为空时返回 ``{A: [...], B: [...]}``；给定分类时返回该分类的列表。"""
    out: Dict[str, List[Dict[str, Any]]] = {}
    for it in items():
        out.setdefault(str(it.get("cat") or "?"), []).append(it)
    if cat:
        key = str(cat).strip().upper()[:1]
        return out.get(key, [])
    return out


def by_priority(pri: str) -> List[Dict[str, Any]]:
    p = str(pri).strip().upper()
    return [it for it in items() if str(it.get("pri") or "").upper() == p]


def by_status(status: str) -> List[Dict[str, Any]]:
    s = str(status).strip().lower()
    return [it for it in items() if str(it.get("status") or "").lower() == s]


def by_device(device_id: str) -> List[Dict[str, Any]]:
    """反查：某个设备上有哪些清单项落到了点位（``map`` 里出现该 deviceId）。"""
    dev = str(device_id).strip()
    out = []
    for it in items():
        for mp in it.get("map") or []:
            if str(mp.get("device") or "") == dev:
                out.append(it)
                break
    return out


def by_param(param_code: str) -> List[Dict[str, Any]]:
    """反查：某个 paramCode 支撑了哪些清单项。"""
    par = str(param_code).strip().upper()
    out = []
    for it in items():
        for mp in it.get("map") or []:
            if str(mp.get("param") or "").strip().upper() == par:
                out.append(it)
                break
    return out


def status_of(no: int) -> str:
    it = get(no)
    return str((it or {}).get("status") or "absent").lower()


def readiness_of(no: int) -> str:
    """清单状态 → ``ready`` / ``partial`` / ``blocked``。"""
    return STATUS_TO_READINESS.get(status_of(no), "blocked")


def is_ready(no: int) -> bool:
    return readiness_of(no) == "ready"


def mapped_points(no: int) -> List[Dict[str, str]]:
    """该项对应的真实点位列表（``[{device, param, semantics}]``）。"""
    it = get(no) or {}
    return [dict(mp) for mp in (it.get("map") or [])]


def note_of(no: int) -> str:
    return str((get(no) or {}).get("note") or "")


def blocks(no: int) -> List[str]:
    """某一项缺了会阻塞哪些 KPI（反向索引在 ``cc_kpi``，此处只做委托）。"""
    try:
        import cc_kpi  # noqa: WPS433
    except Exception:                       # noqa: BLE001
        return []
    return cc_kpi.kpis_blocked_by(no)


def for_kpi(kpi_id: str, *, readiness: Optional[Sequence[str]] = None
            ) -> List[Dict[str, Any]]:
    """某个 KPI 依赖哪些清单项。``readiness`` 可只保留指定就绪度的项。"""
    try:
        import cc_kpi  # noqa: WPS433
    except Exception:                       # noqa: BLE001
        return []
    nos = cc_kpi.requires_of(kpi_id)
    out = []
    for no in nos:
        it = get(no)
        if it is None:
            continue
        if readiness and readiness_of(no) not in set(readiness):
            continue
        out.append(it)
    return out


# ---------------------------------------------------------------------------
# 汇总 / 校验
# ---------------------------------------------------------------------------
def summary() -> Dict[str, Any]:
    """``{byStatus, byCategory, byPriority, totals}``，供报告与 lint 用。"""
    its = items()
    by_status: Dict[str, int] = {s: 0 for s in STATUSES}
    by_cat: Dict[str, Dict[str, int]] = {}
    by_pri: Dict[str, Dict[str, int]] = {p: {"total": 0, "ready": 0} for p in PRIORITIES}
    for it in its:
        s = str(it.get("status") or "").lower()
        by_status[s] = by_status.get(s, 0) + 1
        cat = str(it.get("cat") or "?")
        cd = by_cat.setdefault(cat, {"total": 0, "ready": 0, "partial": 0, "blocked": 0})
        cd["total"] += 1
        cd[readiness_of(int(it.get("no") or 0))] += 1
        pri = str(it.get("pri") or "").upper()
        if pri in by_pri:
            by_pri[pri]["total"] += 1
            if is_ready(int(it.get("no") or 0)):
                by_pri[pri]["ready"] += 1
    return {
        "totals": {"items": len(its), "categories": len(by_cat)},
        "byStatus": by_status,
        "byCategory": by_cat,
        "byPriority": by_pri,
    }


def validate(strict: bool = False) -> List[str]:
    """自检清单本身的结构问题。返回问题列表，空列表表示干净。

    检查项：

    1. 序号 1..N 连续无重复无缺号（N = ``_meta.item_count``）
    2. ``cat`` 都在 ``categories`` 里
    3. ``status`` 在词表内
    4. ``pri`` 在 P0/P1/P2 内
    5. ``map[].device`` 是真实 deviceId（或 ``-`` 表示表级/配置级映射）
    6. ``map[].param`` 能在点位字典里查到（或指向 ``*.json`` / 表名）
    7. ``present`` / ``partial`` 必须有至少一条 ``match != rejected`` 的 ``map``
       —— 除非该项带 ``computed: true``（由其它项算出来的，如 Cpk / OEE）
    8. ``absent`` 的 ``map`` 只能全部是 ``match = rejected``（负面证据），
       出现 ``exact`` 说明其实拿到了，状态该改
    """
    problems: List[str] = []
    its = items()
    cats = set(categories())
    expect = int(meta().get("item_count") or 0)

    nos = sorted(int(it.get("no") or 0) for it in its)
    if expect and len(its) != expect:
        problems.append(f"条目数 {len(its)} ≠ _meta.item_count {expect}")
    if nos != list(range(1, (nos[-1] if nos else 0) + 1)):
        missing = sorted(set(range(1, (nos[-1] if nos else 0) + 1)) - set(nos))
        dupes = sorted({n for n in nos if nos.count(n) > 1})
        if missing:
            problems.append("序号不连续，缺号：" + ", ".join(map(str, missing[:10])))
        if dupes:
            problems.append("序号重复：" + ", ".join(map(str, dupes[:10])))

    try:
        import cc_dict as cd  # noqa: WPS433
        known_devices = {str(d.get("deviceId")) for d in cd.all_devices()}
        known_params = {str(p.get("paramCode")).upper() for p in cd.iter_points()}
    except Exception:                       # noqa: BLE001
        known_devices, known_params = set(), set()

    for it in its:
        no = int(it.get("no") or 0)
        cat = str(it.get("cat") or "")
        st = str(it.get("status") or "").lower()
        pri = str(it.get("pri") or "").upper()
        maps = it.get("map") or []
        effective = [mp for mp in maps
                     if str(mp.get("match") or "exact").lower() != "rejected"]
        if cat not in cats:
            problems.append(f"#{no} 分类 {cat!r} 不在 categories 里")
        if st not in STATUSES:
            problems.append(f"#{no} status {st!r} 不在词表 {STATUSES} 内")
        if pri not in PRIORITIES:
            problems.append(f"#{no} pri {pri!r} 不在 P0/P1/P2 内")
        if st in ("present", "partial") and not effective and not it.get("computed"):
            problems.append(f"#{no} status={st} 但没有有效 map（也没标 computed）")
        if st == "absent" and effective:
            has = ", ".join(f"{m.get('device')}·{m.get('param')}" for m in effective)
            problems.append(f"#{no} status=absent 却有有效 map（{has}），状态该改")
        for mp in maps:
            dev = str(mp.get("device") or "")
            par = str(mp.get("param") or "")
            if known_devices and dev not in known_devices and dev != "-":
                problems.append(f"#{no} map.device {dev!r} 不是真实 deviceId")
            is_ref = ("/" in par) or par.startswith("equipment_") or par == "shift"
            if known_params and par and not is_ref and par.upper() not in known_params:
                problems.append(f"#{no} map.param {par!r} 在点位字典里查不到")

    if strict and not problems:
        return []
    return problems


# ---------------------------------------------------------------------------
# 展示辅助
# ---------------------------------------------------------------------------
def status_zh(status: str) -> str:
    return {
        "present": "已有真实数据",
        "derived": "可由现有数据算出",
        "partial": "只有代理，语义不全",
        "reserved": "表已建但 0 行",
        "absent": "完全没有",
    }.get(str(status).lower(), str(status))


def readiness_zh(r: str) -> str:
    return {"ready": "就绪", "partial": "部分就绪", "blocked": "阻塞"}.get(r, r)


def as_rows(items_: Iterable[Dict[str, Any]]) -> List[List[Any]]:
    """压成表格行：序号 / 分类 / 名称 / 优先级 / 状态 / 就绪度 / 映射点位 / 说明。"""
    rows = []
    for it in items_:
        no = int(it.get("no") or 0)
        maps = "、".join(
            f"{mp.get('device')}·{mp.get('param')}" if mp.get("device") not in (None, "-")
            else str(mp.get("param"))
            for mp in (it.get("map") or [])
        ) or "—"
        rows.append([
            no, it.get("cat"), it.get("name"), it.get("pri"),
            status_zh(status_of(no)), readiness_zh(readiness_of(no)),
            maps, it.get("note") or "—",
        ])
    return rows


__all__ = [
    "STATUSES", "STATUS_TO_READINESS", "READINESS_RANK", "PRIORITIES",
    "path", "load", "clear_cache", "meta", "categories", "items",
    "get", "require",
    "by_category", "by_priority", "by_status", "by_device", "by_param",
    "status_of", "readiness_of", "is_ready", "mapped_points", "note_of",
    "blocks", "for_kpi",
    "summary", "validate",
    "status_zh", "readiness_zh", "as_rows",
]
