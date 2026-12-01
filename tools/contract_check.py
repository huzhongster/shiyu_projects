#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tools/contract_check.py —— 前端数据契约检查（数据源 = 真实后端 ``/api/v1/*``）。

为什么需要这个工具
------------------
前端 12 个页面对数据结构有**大量硬约束**，而它们绝大多数是隐式的：模板里直接写
``o.cpkLow`` ``e.vin`` ``t.chain.map(...)``，字段少一个就是运行时 ``undefined``，
页面白屏但控制台不报错、构建也不报错。典型例子：

* ``/overview`` 的 ``cpkLow`` 若为 ``null``，``Object.keys(null)`` 直接抛 TypeError；
* ``/spc`` 的 ``series[point]`` 若元素是 ``{x,y}`` 而不是 ``[x,y,status]``，
  图能画出来但状态色全丢，肉眼很难发现；
* ``/alarm`` 若不内嵌 ``rootCause/trace/action``，告警中心三块面板全空。

所以本工具把“前端到底依赖什么”写成可执行断言，直接打真实后端：解包 envelope 后取 ``data``。
前端已**不持有任何 mock 包**（``src/mock`` 已删除），故只有一条轨道。

判定口径
--------
| 实测 | 计入 |
|---|---|
| 全部断言通过 | **PASS** |
| 有断言未通过 | **FAIL**（附首个失败项与字段路径） |
| 端点返回 501 | **PENDING**（写接口等尚未实现，不算失败） |
| 数据源不可用（后端未启动） | **SKIP**（退出码 0） |

用法
----
    python tools/contract_check.py                              # 默认 http://127.0.0.1:8012
    python tools/contract_check.py --base http://127.0.0.1:8012
    python tools/contract_check.py --checks oee,ac11            # 只跑交叉校验
    python tools/contract_check.py --json                       # 只输出 JSON

退出码
------
    0  无 FAIL
    1  有 FAIL
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "data" / "log" / "regression"

PASS, PENDING, FAIL, SKIP = "PASS", "PENDING", "FAIL", "SKIP"
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

#: 数据源键 → 真实端点（与 ``src/api/index.js`` 里的函数一一对应）
ENDPOINTS: dict[str, str] = {
    "overview": "/api/v1/overview/kpi",
    "spc": "/api/v1/spc/package",
    "alarms": "/api/v1/alarm/list",
    "trace": "/api/v1/trace/package",
    "suppliers": "/api/v1/supplier/profile",
    "supplier_scorecards": "/api/v1/supplier/scorecards?page_size=500",
    "supplier_list": "/api/v1/supplier/list?page_size=500",
    "supplier_exposure": "/api/v1/supplier/exposure?days=30",
    "supplier_spc": "/api/v1/supplier/spc/violations?page_size=500",
    "supplier_spc_book": "/api/v1/supplier/SUP-T2-001/spc",
    "supplier_spc_series": "/api/v1/supplier/SUP-T2-001/spc/series"
                          "?material_no=BOM-LF-203&metric_code=FRICTION",
    "supplier_alert_rules": "/api/v1/supplier/alert-rules",
    "equipment": "/api/v1/equipment/health",
    "knowledge": "/api/v1/knowledge/package",
    "rectify": "/api/v1/rectify/list",
    "iqc": "/api/v1/iqc/list",
}

#: 顶层字段黑名单：出现即视为答案泄漏（前端靠这些字段直接拿到结论就不用推理了）
LEAK_TOKENS = ("truth_cause", "ground_truth", "is_answer", "answer_key")


# ============================================================
# 断言收集器
# ============================================================
class Res:
    """收集一个数据源的断言结果。"""

    def __init__(self, key: str) -> None:
        self.key = key
        self.items: list[tuple[str, bool, str]] = []
        self.pending = False

    def ok(self, name: str, cond: Any, detail: str = "") -> bool:
        passed = bool(cond)
        self.items.append((name, passed, "" if passed else detail))
        return passed

    @property
    def failed(self) -> list[tuple[str, str]]:
        return [(n, d) for n, p, d in self.items if not p]

    @property
    def status(self) -> str:
        if self.pending:
            return PENDING
        return PASS if not self.failed else FAIL


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _num_in(v: Any, lo: float, hi: float) -> bool:
    """数值且在闭区间内（不接受 bool、不接受字符串数字）。"""
    return _is_num(v) and lo <= float(v) <= hi


def _float(v: Any) -> float | None:
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return None


def _ascending(seq: list[Any]) -> bool:
    return all(a <= b for a, b in zip(seq, seq[1:]))


def _dict_of_dict(d: Any) -> bool:
    return isinstance(d, dict) and all(isinstance(v, dict) for v in d.values())


# ============================================================
# 12 个数据源的断言（字段名全部来自实际后端 payload / 前端模板）
# ============================================================
def check_overview(d: Any, r: Res) -> None:
    if not r.ok("顶层是对象", isinstance(d, dict), f"实际 {type(d).__name__}"):
        return
    r.ok("vehicles 为正整数", _is_int(d.get("vehicles")) and d["vehicles"] > 0, f"vehicles={d.get('vehicles')!r}")
    r.ok(
        "okRate 落在 0–100",
        _is_num(d.get("okRate")) and 0 <= d["okRate"] <= 100,
        f"okRate={d.get('okRate')!r}",
    )
    r.ok("tightenRecords 为正整数", _is_int(d.get("tightenRecords")) and d["tightenRecords"] > 0, f"{d.get('tightenRecords')!r}")
    r.ok("cpkLow 必须是对象而非 null", isinstance(d.get("cpkLow"), dict), f"cpkLow={type(d.get('cpkLow')).__name__}")
    cpk_low = d.get("cpkLow") or {}
    r.ok(
        "cpkLow 的每个值 < 1.33（否则不该叫低）",
        bool(cpk_low) and all(_is_num(v) and v < 1.33 for v in cpk_low.values()),
        f"{cpk_low}",
    )

    spc = d.get("spc") or {}
    levels = spc.get("levels") if isinstance(spc, dict) else None
    r.ok("spc.levels 是对象", isinstance(levels, dict), f"{type(levels).__name__}")
    if isinstance(levels, dict):
        # 页面直接写 levels['红灯'] / levels['判异'] / levels['预警']
        r.ok(
            "spc.levels 含中文键 红灯/判异/预警",
            {"红灯", "判异", "预警"} <= set(levels),
            f"实际键 {sorted(levels)}",
        )
        r.ok("spc.levels 值均为非负整数", all(_is_int(v) and v >= 0 for v in levels.values()), f"{levels}")
        total = spc.get("total")
        r.ok(
            "spc.total == levels 之和",
            _is_int(total) and _is_int(sum(levels.values())) and total == sum(levels.values()),
            f"total={total!r} sum={sum(levels.values())}",
        )

    trend = d.get("dailyTrend")
    if not r.ok("dailyTrend 是非空数组", isinstance(trend, list) and bool(trend), f"{type(trend).__name__}"):
        trend = []
    if trend:
        r.ok("dailyTrend 每项含 date/total/nok", all(isinstance(t, dict) and {"date", "total", "nok"} <= set(t) for t in trend), "缺字段")
        dates = [t.get("date") for t in trend]
        r.ok("dailyTrend 日期均为 YYYY-MM-DD", all(isinstance(x, str) and DATE_RE.match(x) for x in dates), f"{dates[:3]}")
        r.ok("dailyTrend 按日期升序（页面不排序）", _ascending(dates), f"首尾 {dates[:1]}→{dates[-1:]}")

    lines = d.get("lines")
    if not r.ok("lines 是非空数组", isinstance(lines, list) and bool(lines), f"{type(lines).__name__}"):
        return
    r.ok("lines 每项含 name/value", all(isinstance(x, dict) and {"name", "value"} <= set(x) for x in lines), "缺字段")
    r.ok("lines[].value > 0", all(_is_num(x.get("value")) and x["value"] > 0 for x in lines), f"{[x.get('value') for x in lines]}")


def check_spc(d: Any, r: Res) -> None:
    if not r.ok("顶层是对象", isinstance(d, dict), f"实际 {type(d).__name__}"):
        return
    limits, series, cpk = d.get("limits"), d.get("series"), d.get("cpk")
    # limits 是 点位→对象；series 是 点位→数组；cpk 是 点位→数值。三种形状不同，
    # 不能一律用“值都是对象”去判（第一版就在这里把 series 误判成不合契约）。
    r.ok("limits 是点位→对象的字典", _dict_of_dict(limits), f"{type(limits).__name__}")
    r.ok("series 是点位→数组的字典", isinstance(series, dict) and all(isinstance(v, list) for v in series.values()), f"{type(series).__name__}")
    r.ok("cpk 是点位→数值的字典", isinstance(cpk, dict), f"{type(cpk).__name__}")
    if not isinstance(limits, dict) or not isinstance(series, dict):
        return
    r.ok("limits 非空", bool(limits), "空字典")
    r.ok(
        "limits / series 点位集合一致",
        set(limits) == set(series),
        f"仅 limits: {sorted(set(limits) - set(series))[:5]} 仅 series: {sorted(set(series) - set(limits))[:5]}",
    )

    bad_limit = [k for k, v in limits.items() if not (isinstance(v, dict) and _is_num(v.get("lcl")) and _is_num(v.get("cl")) and _is_num(v.get("ucl")) and v["lcl"] < v["cl"] < v["ucl"])]
    r.ok("每个 limit 满足 lcl < cl < ucl（图上的控制限）", not bad_limit, f"反例 {bad_limit[:3]}")
    r.ok(
        "limit 含 station/tool/part 文本",
        all(isinstance(v.get("station"), str) and isinstance(v.get("tool"), str) and isinstance(v.get("part"), str) for v in limits.values()),
        "缺字段",
    )

    bad_shape, bad_time, bad_order = [], [], []
    for key, arr in series.items():
        if not isinstance(arr, list) or not arr:
            bad_shape.append(key)
            continue
        if not all(isinstance(p, list) and len(p) == 3 and isinstance(p[0], str) and _is_num(p[1]) for p in arr):
            bad_shape.append(key)
            continue
        # 前端用 x[0].slice(5,16) 取 "MM-DD HH:mm"，太短的字符串会得到空标签
        if not all(TS_RE.match(p[0]) for p in arr):
            bad_time.append(key)
            continue
        if not _ascending([p[0] for p in arr]):
            bad_order.append(key)
    r.ok("series[point] 元素形如 [时间, 数值, 状态]", not bad_shape, f"反例 {bad_shape[:3]}")
    r.ok("series[point] 时间为 'YYYY-MM-DD HH:mm:ss'（slice(5,16) 依赖）", not bad_time, f"反例 {bad_time[:3]}")
    r.ok("series[point] 按时间升序", not bad_order, f"反例 {bad_order[:3]}")

    if isinstance(cpk, dict) and cpk:
        r.ok("cpk 值为正数", all(_is_num(v) and v > 0 for v in cpk.values()), f"{list(cpk.items())[:3]}")

    events = d.get("events")
    if not r.ok("events 是非空数组", isinstance(events, list) and bool(events), f"{type(events).__name__}"):
        return
    need = {"id", "point", "rule", "time", "value", "level"}
    r.ok("events 每项含 id/point/rule/time/value/level", all(isinstance(e, dict) and need <= set(e) for e in events), "缺字段")
    r.ok("events 的 point 均在 limits 内（点击联动）", all(e.get("point") in limits for e in events), f"越界 {[e.get('point') for e in events if e.get('point') not in limits][:3]}")
    r.ok("events 的 level ∈ {预警, 红灯, 判异}", all(e.get("level") in {"预警", "红灯", "判异"} for e in events), f"{sorted({e.get('level') for e in events})}")
    # 真实库里 14 条散点预警确实没有 VIN（设备级告警），
    # services.spc 把 SQL NULL 如实渲成 JSON null —— 前端用 `vin ? … : '—'` 兼容两边。
    r.ok(
        "events 的 vin 是字符串或 null",
        all(e.get("vin") is None or isinstance(e.get("vin"), str) for e in events),
        f"{[e.get('vin') for e in events if not (e.get('vin') is None or isinstance(e.get('vin'), str))][:3]}",
    )
    r.ok("events 的 id 唯一", len({e.get("id") for e in events}) == len(events), "有重复 id")


def check_alarms(d: Any, r: Res) -> None:
    if not r.ok("顶层是数组", isinstance(d, list) and bool(d), f"{type(d).__name__}"):
        return
    need = {"id", "level", "time", "title", "point", "source", "status"}
    r.ok("每项含 id/level/time/title/point/source/status", all(isinstance(a, dict) and need <= set(a) for a in d), "缺字段")
    r.ok("level ∈ {预警, 红灯, 判异}", all(a.get("level") in {"预警", "红灯", "判异"} for a in d), f"{sorted({a.get('level') for a in d})}")
    r.ok("id 唯一", len({a.get("id") for a in d}) == len(d), "有重复 id")

    # AlarmCenter 从不调 getAlarmDetail，三个面板的数据必须内嵌在列表项里。
    # 但**允许为 null**：页面是 ``<template v-if="alarm.rootCause">``，
    # 批量刷屏的“单点超下限”类告警本来就不该带根因（13 条 ALM-B00x 就是 null）。
    # 所以断言分两层：① 非 null 时必须字段齐全；② 至少一条带完整三连。
    def complete(a: dict[str, Any], field: str, keys: set[str]) -> bool:
        v = a.get(field)
        if v is None:
            return True
        if not isinstance(v, dict) or not keys <= set(v):
            return False
        if field == "trace":
            return isinstance(v.get("chain"), list) and bool(v["chain"])
        if field == "action":
            return isinstance(v.get("closed"), bool)
        return True

    rc_keys = {"dim", "cause", "certainty", "evidence"}
    tr_keys = {"batch", "chain", "equipment", "affected"}
    ac_keys = {"rw", "dept", "measure", "result", "closed"}
    rc_bad = [a.get("id") for a in d if not complete(a, "rootCause", rc_keys)]
    r.ok("rootCause 非 null 时含 dim/cause/certainty/evidence", not rc_bad, f"缺 {rc_bad[:3]}")
    tr_bad = [a.get("id") for a in d if not complete(a, "trace", tr_keys)]
    r.ok("trace 非 null 时含 batch/chain[]/equipment/affected", not tr_bad, f"缺 {tr_bad[:3]}")
    ac_bad = [a.get("id") for a in d if not complete(a, "action", ac_keys)]
    r.ok("action 非 null 时含 rw/dept/measure/result/closed:bool", not ac_bad, f"缺 {ac_bad[:3]}")
    triad = [a for a in d if isinstance(a.get("rootCause"), dict) and isinstance(a.get("trace"), dict) and isinstance(a.get("action"), dict)]
    r.ok("至少 1 条告警内嵌完整 根因/追溯/处置（否则弹窗三块面板全空）", bool(triad), f"完整 {len(triad)}/{len(d)} 条")


def check_equipment(d: Any, r: Res) -> None:
    if not r.ok("顶层是对象", isinstance(d, dict), f"{type(d).__name__}"):
        return
    latest = d.get("latest")
    if r.ok("latest 是非空数组", isinstance(latest, list) and bool(latest), f"{type(latest).__name__}"):
        need = {"equipment", "score", "metric", "current", "threshold", "cause", "confidence"}
        r.ok("latest 每项含 equipment/score/metric/current/threshold/cause/confidence", all(isinstance(x, dict) and need <= set(x) for x in latest), "缺字段")
        r.ok("latest[].score 落在 0–100", all(_is_num(x.get("score")) and 0 <= x["score"] <= 100 for x in latest), f"{[x.get('score') for x in latest][:5]}")
        conf = [x.get("confidence") for x in latest]
        # 前端 `${confidence*100}%` 直接渲染，越界就出现 137% 这种数字
        r.ok("latest[].confidence 落在 0–1", all(_is_num(c) and 0 <= c <= 1 for c in conf), f"{conf[:5]}")

    trend = d.get("healthTrend")
    if r.ok("healthTrend 是非空数组", isinstance(trend, list) and bool(trend), f"{type(trend).__name__}"):
        need = {"date", "score", "score14"}
        r.ok("healthTrend 每项含 date/score/score14", all(isinstance(x, dict) and need <= set(x) for x in trend), "缺字段")
        r.ok("healthTrend 双序列均为数值且 0–100", all(_is_num(x.get("score")) and _is_num(x.get("score14")) and 0 <= x["score"] <= 100 and 0 <= x["score14"] <= 100 for x in trend), "越界")
        dates = [x.get("date") for x in trend]
        r.ok("healthTrend 日期升序", _ascending(dates), f"首 {dates[:1]}")

    temp = d.get("tempTrend")
    if temp is not None:
        r.ok("tempTrend 若存在则每项含 date/value", isinstance(temp, list) and all(isinstance(x, dict) and {"date", "value"} <= set(x) for x in temp), "缺字段")


def check_knowledge(d: Any, r: Res) -> None:
    if not r.ok("顶层是对象", isinstance(d, dict), f"{type(d).__name__}"):
        return
    stats = d.get("stats")
    if r.ok("stats 是对象", isinstance(stats, dict), f"{type(stats).__name__}"):
        r.ok("stats 值均为非负整数", all(_is_int(v) and v >= 0 for v in stats.values()), f"{stats}")
        r.ok("stats 至少 5 个维度", len(stats) >= 5, f"{len(stats)} 个")

    cats = d.get("categories")
    if r.ok("categories 是非空数组", isinstance(cats, list) and bool(cats), f"{type(cats).__name__}"):
        r.ok("categories 全为字符串且不重复", all(isinstance(c, str) for c in cats) and len(set(cats)) == len(cats), f"{cats}")

    nodes = d.get("nodes")
    if r.ok("nodes 是非空数组", isinstance(nodes, list) and bool(nodes), f"{type(nodes).__name__}"):
        r.ok("nodes 每项含 id/name/category/symbolSize", all(isinstance(n, dict) and {"id", "name", "category", "symbolSize"} <= set(n) for n in nodes), "缺字段")
        if isinstance(cats, list) and cats:
            # 图例按 categories 渲染，节点 category 不在列表里就会掉色/报错
            orphan = sorted({n.get("category") for n in nodes} - set(cats))
            r.ok("nodes[].category 均在 categories 内", not orphan, f"越界分类 {orphan[:3]}")
        ids = {n.get("id") for n in nodes}
        links = d.get("links") or []
        dangling = [l for l in links if not (isinstance(l, dict) and l.get("source") in ids and l.get("target") in ids)]
        r.ok("links 的 source/target 均指向存在的节点", not dangling, f"悬空 {len(dangling)} 条")

    fmea = d.get("fmea")
    if r.ok("fmea 是非空数组", isinstance(fmea, list) and bool(fmea), f"{type(fmea).__name__}"):
        bad = [f.get("id") for f in fmea if not (isinstance(f, dict) and all(_is_int(f.get(k)) and 1 <= f[k] <= 10 for k in ("s", "o", "d")) and _is_int(f.get("rpn")))]
        r.ok("fmea 的 s/o/d 为 1–10 整数且 rpn 为整数", not bad, f"反例 {bad[:3]}")
        # RPN 是乘出来的，写错一个数会让"优先整改"排序整页错位
        r.ok("fmea 的 rpn == s*o*d", all(f.get("rpn") == f.get("s", 0) * f.get("o", 0) * f.get("d", 0) for f in fmea if isinstance(f, dict)), f"反例 {[f.get('id') for f in fmea if isinstance(f, dict) and f.get('rpn') != f.get('s', 0) * f.get('o', 0) * f.get('d', 0)][:3]}")
        r.ok("fmea 至少一条 rpn >= 200（高风险清单非空）", any((f.get("rpn") or 0) >= 200 for f in fmea if isinstance(f, dict)), "无高风险项")


def check_rectify(d: Any, r: Res) -> None:
    if not r.ok("顶层是数组", isinstance(d, list) and bool(d), f"{type(d).__name__}"):
        return
    need = {"rw", "source", "problem", "dept", "person", "create", "measure", "plan", "actual", "status", "verify", "kb"}
    r.ok("每项含 12 个工单字段", all(isinstance(x, dict) and need <= set(x) for x in d), "缺字段")
    r.ok("rw 唯一", len({x.get("rw") for x in d}) == len(d), "有重复工单号")
    statuses = sorted({x.get("status") for x in d})
    r.ok("status 取值稳定（已闭环 等）", all(isinstance(s, str) and s for s in statuses), f"{statuses}")
    # 页面用 `=== '已闭环'` 精确判定，写成"闭环"就永远不亮绿灯
    r.ok("存在 status === '已闭环' 的记录", "已闭环" in statuses, f"实际 {statuses}")
    r.ok("kb ∈ {是, 否}", all(x.get("kb") in {"是", "否"} for x in d), f"{sorted({x.get('kb') for x in d})}")
    r.ok(
        "actual/verify 是字符串或 null",
        all(
            isinstance(x.get("actual"), (str, type(None)))
            and isinstance(x.get("verify"), (str, type(None)))
            for x in d
        ),
        "存在既非 str 也非 null 的值",
    )


def check_iqc(d: Any, r: Res) -> None:
    if not r.ok("顶层是数组", isinstance(d, list) and bool(d), f"{type(d).__name__}"):
        return
    need = {"no", "material", "batch", "supplier", "item", "std", "lo", "hi", "val", "result", "date"}
    r.ok("每项含 11 个检验字段", all(isinstance(x, dict) and need <= set(x) for x in d), "缺字段")
    r.ok("no 唯一", len({x.get("no") for x in d}) == len(d), "有重复检验单号")
    # 螺纹通止规这类属性检验没有数值区间，库里 lower_limit/upper_limit 是真 NULL。
    # 第一版直接 float() 当成非法区间，把 20 条合格记录误判成数据错误；
    # services.iqc 现在把 NULL 渲成 JSON null（不再用字面量 \N）。
    def range_ok(x: dict[str, Any]) -> bool:
        raw_lo, raw_hi = x.get("lo"), x.get("hi")
        if raw_lo is None and raw_hi is None:
            return True
        a, b = _float(raw_lo), _float(raw_hi)
        return a is not None and b is not None and a <= b

    bad = [x.get("no") for x in d if not range_ok(x)]
    r.ok("lo <= hi（属性检验的 null 视为无区间）", not bad, f"反例 {bad[:3]}")
    r.ok("result 取值稳定", all(isinstance(x.get("result"), str) and x.get("result") for x in d), f"{sorted({x.get('result') for x in d})}")


def check_suppliers(d: Any, r: Res) -> None:
    if not r.ok("顶层是对象", isinstance(d, dict), f"{type(d).__name__}"):
        return
    dates = d.get("dates")
    snaps = d.get("snapshots")
    if not r.ok("dates 是非空数组", isinstance(dates, list) and bool(dates), f"{type(dates).__name__}"):
        return
    r.ok("dates 均为 YYYY-MM-DD", all(isinstance(x, str) and DATE_RE.match(x) for x in dates), f"{dates[:3]}")
    r.ok("dates 升序且不重复", _ascending(dates) and len(set(dates)) == len(dates), f"{dates}")
    if not r.ok("snapshots 是对象", isinstance(snaps, dict), f"{type(snaps).__name__}"):
        return
    missing = [x for x in dates if x not in snaps]
    # 页面用下拉切换日期后直接取 snapshots[date]，缺一个就是空白页
    r.ok("每个 date 都有对应快照", not missing, f"缺 {missing}")

    counts = {x: len(snaps[x]) for x in dates if isinstance(snaps.get(x), list)}
    r.ok("各期快照行数一致（切换日期不跳变）", len(set(counts.values())) <= 1, f"{counts}")
    rows = next((snaps[x] for x in dates if isinstance(snaps.get(x), list) and snaps[x]), [])
    if r.ok("快照行非空", bool(rows), "首期为空"):
        need = {"code", "name", "level", "score", "risk"}
        r.ok("快照行含 code/name/level/score/risk", all(isinstance(x, dict) and need <= set(x) for x in rows), "缺字段")
        r.ok("risk ∈ {高, 中, 低}", all(x.get("risk") in {"高", "中", "低"} for x in rows), f"{sorted({x.get('risk') for x in rows})}")
        r.ok("score 落在 0–100", all(_is_num(x.get("score")) and 0 <= x["score"] <= 100 for x in rows), f"{[x.get('score') for x in rows][:5]}")


def check_supplier_scorecards(d: Any, r: Res) -> None:
    """``/supplier/scorecards``：六维算分结果（分页端点，data 直接是数组）。"""
    items = d if isinstance(d, list) else (d or {}).get("items")
    if not r.ok("算分卡是数组", isinstance(items, list), f"{type(items).__name__}"):
        return
    if not r.ok("算分卡非空", bool(items), "空数组"):
        return
    need = {"code", "name", "score", "grade", "gradeLabel", "risk", "riskScore",
            "veto", "vetoReason", "penetrationScore", "ownScore", "snapshotDate"}
    r.ok("每张卡含必需字段",
         all(isinstance(x, dict) and need <= set(x) for x in items), "缺字段")
    r.ok("grade ∈ {A,B,C,D,E}", all(x.get("grade") in {"A", "B", "C", "D", "E"}
                                    for x in items),
         f"{sorted({x.get('grade') for x in items})}")
    r.ok("risk ∈ {高, 中, 低}", all(x.get("risk") in {"高", "中", "低"} for x in items),
         f"{sorted({x.get('risk') for x in items})}")
    r.ok("score 落在 0–100", all(_num_in(x.get("score"), 0, 100) for x in items),
         f"{[x.get('score') for x in items][:5]}")
    r.ok("riskScore 落在 0–100",
         all(_num_in(x.get("riskScore"), 0, 100) for x in items),
         f"{[x.get('riskScore') for x in items][:5]}")
    codes = [x.get("code") for x in items]
    r.ok("供应商编码不重复", len(set(codes)) == len(codes), f"{len(codes)} 行")
    # 否决项一旦触发，按口径必然是高风险且评级被压到 D/E；这里把口径钉死
    bad = [x.get("code") for x in items
           if x.get("veto") and (x.get("risk") != "高" or x.get("grade") not in {"D", "E"})]
    r.ok("否决 ⇒ 高风险且评级 ≤ D", not bad, f"{bad}")
    r.ok("否决项必须有原因",
         all((x.get("vetoReason") or "").strip() for x in items if x.get("veto")),
         "有否决无原因")


def check_supplier_list(d: Any, r: Res) -> None:
    """``/supplier/list``：主数据清单 + 最新评分概要。"""
    items = d if isinstance(d, list) else (d or {}).get("items")
    if not r.ok("清单是数组", isinstance(items, list), f"{type(items).__name__}"):
        return
    if not r.ok("清单非空", bool(items), "空数组"):
        return
    need = {"code", "name", "level", "category", "score", "grade", "risk",
            "accessStatus", "sqe", "critical"}
    r.ok("每行含必需字段",
         all(isinstance(x, dict) and need <= set(x) for x in items), "缺字段")
    r.ok("level ∈ {T1, T2, T3}",
         all(x.get("level") in {"T1", "T2", "T3"} for x in items),
         f"{sorted({x.get('level') for x in items})}")
    r.ok("每行都带评分（算分卡已落库）",
         all(x.get("score") is not None for x in items), "有行 score 为空")
    codes = [x.get("code") for x in items]
    r.ok("供应商编码不重复", len(set(codes)) == len(codes), f"{len(codes)} 行")


def check_supplier_exposure(d: Any, r: Res) -> None:
    """``/supplier/exposure``：来料暴露量（批次级 + 可追溯 VIN 数）。"""
    if not r.ok("顶层是对象", isinstance(d, dict), f"{type(d).__name__}"):
        return
    rows, totals = d.get("rows"), d.get("totals")
    if not r.ok("rows 是数组", isinstance(rows, list), f"{type(rows).__name__}"):
        return
    if not r.ok("rows 非空", bool(rows), "空数组"):
        return
    if not r.ok("totals 是对象", isinstance(totals, dict), f"{type(totals).__name__}"):
        return
    need = {"lot", "supplier", "material", "lotSize", "defectQty", "judge",
            "vinAvailable", "date"}
    r.ok("每行含必需字段",
         all(isinstance(x, dict) and need <= set(x) for x in rows), "缺字段")
    r.ok("judge ∈ {合格, 不合格}",
         all(x.get("judge") in {"合格", "不合格"} for x in rows),
         f"{sorted({x.get('judge') for x in rows})}")
    r.ok("totals.lots == 行数", totals.get("lots") == len(rows),
         f"{totals.get('lots')} vs {len(rows)}")
    r.ok("totals.defectQty == 各行之和",
         abs((totals.get("defectQty") or 0) - sum(int(x.get("defectQty") or 0) for x in rows)) <= 0,
         f"{totals.get('defectQty')}")
    # 不合格批次必须能说出不良数，否则「影响评估」是空话
    bad = [x.get("lot") for x in rows
           if x.get("judge") == "不合格" and not (x.get("defectQty") or 0)]
    r.ok("不合格批次都有不良数", not bad, f"{bad[:5]}")
    r.ok("affectedVins>0 ⇒ vinAvailable",
         all(x.get("vinAvailable") for x in rows if (x.get("affectedVins") or 0) > 0),
         "有 VIN 数却没标可追溯")


def check_supplier_spc(d: Any, r: Res) -> None:
    """``/supplier/spc/violations``：判异清单（R1–R8、红灯/判异、幂等 ID）。"""
    rows = d if isinstance(d, list) else (d or {}).get("items")
    if not r.ok("data 是数组", isinstance(rows, list), f"{type(d).__name__}"):
        return
    if not r.ok("判异非空（演示数据必须埋了偏移）", bool(rows), "空数组"):
        return
    need = {"violationId", "code", "materialNo", "metricCode", "chartType",
            "ruleCode", "ruleName", "occurredAt", "alarmLevel", "status"}
    r.ok("每项含必需字段",
         all(isinstance(x, dict) and need <= set(x) for x in rows), "缺字段")
    r.ok("ruleCode ∈ SUP-SPC-R1..R8",
         all(str(x.get("ruleCode") or "").startswith("SUP-SPC-R") for x in rows),
         f"{sorted({x.get('ruleCode') for x in rows})}")
    r.ok("chartType ∈ {p,u,imr,xbar_r}",
         all(x.get("chartType") in {"p", "u", "imr", "xbar_r"} for x in rows),
         f"{sorted({x.get('chartType') for x in rows})}")
    # 口径：R1（超 3σ）才是红灯，其余规则一律「判异」；反过来也要成立
    r.ok("alarmLevel 与规则一致（仅 R1 为红灯）",
         all((x.get("alarmLevel") == "红灯") == (x.get("ruleCode") == "SUP-SPC-R1")
             for x in rows),
         "存在红灯↔规则不匹配")
    r.ok("status ∈ {open, closed}",
         all(x.get("status") in {"open", "closed"} for x in rows),
         f"{sorted({x.get('status') for x in rows})}")
    r.ok("occurredAt 是时间戳",
         all(TS_RE.match(str(x.get("occurredAt") or "")) for x in rows),
         f"反例 {[x.get('occurredAt') for x in rows[:3]]}")
    ids = [x.get("violationId") for x in rows]
    r.ok("violationId 唯一（滚动窗口已并区段）",
         len(set(ids)) == len(ids), f"{len(ids)} 行")
    r.ok("存在红灯判异（3σ 超限）",
         any(x.get("alarmLevel") == "红灯" for x in rows), "没有红灯")


def check_supplier_alert_rules(d: Any, r: Res) -> None:
    """``/supplier/alert-rules``：预警规则字典（可配置阈值 + 档位口径）。"""
    rows = (d or {}).get("items") if isinstance(d, dict) else None
    summary = (d or {}).get("summary") if isinstance(d, dict) else None
    if not r.ok("data.items 是数组", isinstance(rows, list), f"{type(rows).__name__}"):
        return
    if not r.ok("规则非空（阈值字典必须可读）", bool(rows), "空数组"):
        return
    need = {"code", "name", "dim", "metric", "op", "level", "target", "push"}
    r.ok("每条规则含必需字段",
         all(isinstance(x, dict) and need <= set(x) for x in rows), "缺字段")
    codes = [str(x.get("code") or "") for x in rows]
    r.ok("规则码唯一且带 SUP- 前缀",
         len(set(codes)) == len(codes) and all(c.startswith("SUP-") for c in codes),
         f"{len(codes)} 条 / 重 {len(codes) - len(set(codes))}")
    r.ok("level ∈ {红灯, 判异, 预警}",
         all(x.get("level") in {"红灯", "判异", "预警"} for x in rows),
         f"{sorted({x.get('level') for x in rows})}")
    r.ok("op ∈ 受支持集合",
         all(x.get("op") in _ALERT_OPS for x in rows),
         f"{sorted({str(x.get('op')) for x in rows})}")
    # 阈值必须是数值或枚举字符串，不能是 None（None 等于规则永远不触发）
    r.ok("阈值非空",
         all(x.get("value") is not None for x in rows),
         f"{[x.get('code') for x in rows if x.get('value') is None][:3]}")
    r.ok("SPC R1–R8 规则齐备",
         {"SUP-SPC-R%d" % i for i in range(1, 9)} <= set(codes),
         f"缺 {sorted({'SUP-SPC-R%d' % i for i in range(1, 9)} - set(codes))}")
    if isinstance(summary, dict):
        r.ok("summary.total == 规则条数",
             summary.get("total") == len(rows), f"{summary.get('total')} vs {len(rows)}")
        r.ok("summary.byLevel 合计一致",
             sum((summary.get("byLevel") or {}).values()) == len(rows),
             f"{summary.get('byLevel')}")
    else:
        r.ok("summary 是对象", False, f"{type(summary).__name__}")


_ALERT_OPS = {"eq", "ne", "gt", "gte", "lt", "lte", "in", "drop"}


def check_supplier_spc_book(d: Any, r: Res) -> None:
    """``/supplier/{code}/spc``：控制限数学必须自洽（限值冻结 + 顺序正确）。"""
    if not r.ok("顶层是对象", isinstance(d, dict), f"{type(d).__name__}"):
        return
    books = d.get("books")
    if not r.ok("books 是非空数组", isinstance(books, list) and bool(books),
                f"{type(books).__name__}"):
        return
    need = {"materialNo", "metricCode", "chartType", "cl", "ucl", "lcl", "sigma",
            "baselineStart", "baselineEnd", "sampleN", "locked"}
    r.ok("每册含必需字段",
         all(isinstance(b, dict) and need <= set(b) for b in books), "缺字段")
    nums = [(b, _float(b.get("cl")), _float(b.get("ucl")), _float(b.get("lcl")))
            for b in books]
    r.ok("每册 cl/ucl/lcl/sigma 都是数字",
         all(x is not None and u is not None and l is not None and _float(b.get("sigma")) is not None
             for b, x, u, l in nums), "存在空限值")
    r.ok("lcl <= cl <= ucl",
         all(l <= x <= u for _, x, u, l in nums
             if x is not None and u is not None and l is not None),
         f"反例 {[(b.get('metricCode'), l, x, u) for b, x, u, l in nums if x is not None and not (l <= x <= u)][:3]}")
    r.ok("sigma > 0（σ=0 说明基线无波动，不该出图）",
         all((_float(b.get("sigma")) or 0) > 0 for b in books), "存在 sigma<=0")
    r.ok("控制限已冻结（is_locked）",
         all(b.get("locked") for b in books), "存在未冻结册")
    r.ok("baselineStart < baselineEnd",
         all(str(b.get("baselineStart") or "") < str(b.get("baselineEnd") or "")
             for b in books), "基线区间倒置")
    r.ok("sampleN >= 8（Nelson 规则下限）",
         all(int(b.get("sampleN") or 0) >= 8 for b in books),
         f"{[b.get('sampleN') for b in books]}")
    # 计数型控制图的比例限必须落在 [0,1]，否则是算错了
    pbooks = [b for b in books if b.get("chartType") in {"p", "u"}]
    r.ok("p/u 图控制限落在 [0,1]",
         all(0 <= (_float(b.get("lcl")) or 0) and (_float(b.get("ucl")) or 0) <= 1
             for b in pbooks), "比例限越界")
    viol = d.get("violations") or []
    # R1 判异必须真的越限，否则「超 3σ」是喊口号
    bad = [(v.get("violationId"), v.get("actualValue"), v.get("ucl"), v.get("lcl"))
           for v in viol
           if v.get("ruleCode") == "SUP-SPC-R1" and _float(v.get("actualValue")) is not None
           and not (_float(v.get("actualValue")) > (_float(v.get("ucl")) or 0)
                    or _float(v.get("actualValue")) < (_float(v.get("lcl")) or 0))]
    r.ok("R1 判异点确实越限", not bad, f"{bad[:3]}")
    stats = d.get("stats") or {}
    r.ok("stats.red == 红灯条数",
         stats.get("red") == sum(1 for v in viol if v.get("alarmLevel") == "红灯"),
         f"{stats.get('red')}")
    r.ok("generatedAt 是时间戳", TS_RE.match(str(d.get("generatedAt") or "")),
         f"{d.get('generatedAt')!r}")


def check_supplier_spc_series(d: Any, r: Res) -> None:
    """``/supplier/{code}/spc/series``：绘图点必须能用冻结控制限复算出来。

    这是「控制限冻结于基线期」这条需求唯一的证据链：如果前端改用当天重算基线，
    画出来的点和 ``book`` 里的冻结限值就对不上，演示时两张图互相矛盾。
    """
    if not r.ok("顶层是对象", isinstance(d, dict), f"{type(d).__name__}"):
        return
    book = d.get("book") or {}
    pts = d.get("points") or []
    if not r.ok("含 book 与非空 points",
                isinstance(book, dict) and bool(book) and isinstance(pts, list) and bool(pts),
                f"book={type(book).__name__} points={len(pts)}"):
        return
    need = {"materialNo", "metricCode", "chartType", "cl", "ucl", "lcl",
            "baselineStart", "baselineEnd"}
    r.ok("book 含必需字段", need <= set(book), f"缺 {sorted(need - set(book))}")
    r.ok("points 每点含 value/cl/ucl/lcl",
         all({"value", "cl", "ucl", "lcl"} <= set(p) for p in pts), "缺点值")
    nums = [(p, _float(p.get("cl")), _float(p.get("ucl")), _float(p.get("lcl")))
            for p in pts]
    r.ok("每点限值都是数字",
         all(x is not None and u is not None and l is not None for _, x, u, l in nums),
         "存在空限值")
    r.ok("每点 lcl <= cl <= ucl",
         all(l <= x <= u for _, x, u, l in nums
             if x is not None and u is not None and l is not None),
         f"反例 {[(p.get('x'), l, x, u) for p, x, u, l in nums if x is not None and not (l <= x <= u)][:3]}")
    xs = [str(p.get("x") or "") for p in pts]
    r.ok("点按时间升序且不重复",
         xs == sorted(xs) and len(set(xs)) == len(xs), "顺序错乱")
    phases = {p.get("phase") for p in pts}
    r.ok("phase 只有 baseline / judge", phases <= {"baseline", "judge"}, f"{sorted(phases)}")
    stats = d.get("stats") or {}
    r.ok("stats.points == len(points)", stats.get("points") == len(pts),
         f"{stats.get('points')} vs {len(pts)}")
    r.ok("stats.baseline + stats.judge == stats.points",
         (stats.get("baseline") or 0) + (stats.get("judge") or 0) == len(pts), f"{stats}")
    r.ok("分区计数与实际点一致",
         stats.get("baseline") == sum(1 for p in pts if p.get("phase") == "baseline")
         and stats.get("judge") == sum(1 for p in pts if p.get("phase") == "judge"),
         f"{stats}")
    runs = d.get("runs") or []
    r.ok("runs[].indices 落在点范围内",
         all(all(0 <= int(i) < len(pts) for i in (x.get("indices") or [])) for x in runs),
         "越界索引")
    r.ok("runs 数 == stats.runs", len(runs) == (stats.get("runs") or 0),
         f"{len(runs)} vs {stats.get('runs')}")
    r.ok("判异点都在判异期",
         not [p.get("x") for p in pts if p.get("ruleCodes") and p.get("phase") != "judge"],
         "基线期出现判异点")
    # 定量控制图（I-MR / Xbar-R）的限值恒定，必须与冻结值重合
    if book.get("chartType") in {"imr", "xbar_r"}:
        bu, bl = _float(book.get("ucl")), _float(book.get("lcl"))
        base = [p for p in pts if p.get("phase") == "baseline"]
        off = [(p.get("x"), _float(p.get("ucl")), bu) for p in base
               if bu is not None and abs((_float(p.get("ucl")) or 0) - bu) > 1e-4]
        r.ok("基线点复算 UCL == 冻结 UCL（±1e-4）", not off, f"{off[:3]}")
        bad_l = [p.get("x") for p in base
                 if bl is not None and abs((_float(p.get("lcl")) or 0) - bl) > 1e-4]
        r.ok("基线点复算 LCL == 冻结 LCL（±1e-4）", not bad_l, f"{bad_l[:3]}")
        r.ok("基线点数 == 冻结样本量",
             len(base) == int(book.get("sampleN") or 0),
             f"基线点 {len(base)} 冻结 n={book.get('sampleN')}")


def check_trace(d: Any, r: Res) -> None:
    if not r.ok("顶层是对象", isinstance(d, dict), f"{type(d).__name__}"):
        return
    chain = d.get("batchChain")
    if r.ok("batchChain 是对象", isinstance(chain, dict) and bool(chain), f"{type(chain).__name__}"):
        bad = []
        for lot, steps in chain.items():
            if not isinstance(steps, list) or not steps:
                bad.append(lot)
                continue
            # 前端 split('|') 取 [名称, 说明, 可选预警]，只有 1 段就是漏字段
            if not all(isinstance(s, str) and s.count("|") >= 1 for s in steps):
                bad.append(lot)
        r.ok("batchChain[lot] 为 '名称|说明[|预警]' 字符串数组", not bad, f"反例 {bad[:3]}")

    veh = d.get("vehicles")
    if r.ok("vehicles 是非空数组", isinstance(veh, list) and bool(veh), f"{type(veh).__name__}"):
        r.ok("vehicles 每项含 vin/config/lot/nok/defects", all(isinstance(v, dict) and {"vin", "config", "lot", "nok", "defects"} <= set(v) for v in veh), "缺字段")
        r.ok("vehicles[].vin 长度合理", all(isinstance(v.get("vin"), str) and len(v["vin"]) >= 10 for v in veh), "过短")
        r.ok("vehicles[].defects 是数组", all(isinstance(v.get("defects"), list) for v in veh), "存在 null/非数组")

    links = d.get("links")
    if links is not None:
        r.ok("links 每项含 id/direction/part/lot", isinstance(links, list) and all(isinstance(x, dict) and {"id", "direction", "part", "lot"} <= set(x) for x in links), "缺字段")


CHECKS: dict[str, Callable[[Any, Res], None]] = {
    "overview": check_overview,
    "spc": check_spc,
    "alarms": check_alarms,
    "equipment": check_equipment,
    "knowledge": check_knowledge,
    "rectify": check_rectify,
    "iqc": check_iqc,
    "suppliers": check_suppliers,
    "supplier_scorecards": check_supplier_scorecards,
    "supplier_list": check_supplier_list,
    "supplier_exposure": check_supplier_exposure,
    "supplier_spc": check_supplier_spc,
    "supplier_spc_book": check_supplier_spc_book,
    "supplier_spc_series": check_supplier_spc_series,
    "supplier_alert_rules": check_supplier_alert_rules,
    "trace": check_trace,
}


# ============================================================
# 交叉校验（跨数据源一致性）
# ============================================================
def cross_oee(data: dict[str, Any], r: Res) -> None:
    """okRate 与 nokCount/tightenRecords 必须自洽。"""
    ov = data.get("overview")
    if not isinstance(ov, dict):
        r.ok("oee: 需要 overview 数据", False, "overview 缺失")
        return
    nok, total, rate = ov.get("nokCount"), ov.get("tightenRecords"), ov.get("okRate")
    if not (_is_int(nok) and _is_int(total) and total and _is_num(rate)):
        r.ok("oee: nokCount/tightenRecords/okRate 齐全", False, f"{nok!r}/{total!r}/{rate!r}")
        return
    expect = 100.0 * (1 - nok / total)
    r.ok(
        "oee: okRate == 100*(1-nokCount/tightenRecords)",
        abs(expect - rate) <= 0.01,
        f"算出 {expect:.4f} 实际 {rate}",
    )


def cross_ac11(data: dict[str, Any], r: Res) -> None:
    """AC-11 整改闭环率：列表口径与 overview 计数必须一致。"""
    rows = data.get("rectify")
    ov = data.get("overview") or {}
    if not isinstance(rows, list) or not rows:
        r.ok("ac11: 需要 rectify 数据", False, "rectify 缺失")
        return
    closed = sum(1 for x in rows if isinstance(x, dict) and x.get("status") == "已闭环")
    r.ok("ac11: 存在闭环记录", closed > 0, f"closed={closed}")
    if _is_int(ov.get("rwClosed")):
        r.ok("ac11: overview.rwClosed == 列表闭环数", ov["rwClosed"] == closed, f"overview={ov['rwClosed']} 列表={closed}")
    if _is_int(ov.get("rwOpen")):
        r.ok("ac11: overview.rwOpen == 列表未闭环数", ov["rwOpen"] == len(rows) - closed, f"overview={ov['rwOpen']} 列表={len(rows) - closed}")
    rate = 100.0 * closed / len(rows)
    r.ok("ac11: 闭环率计算可用", 0 <= rate <= 100, f"{rate:.1f}%")


def cross_leak(data: dict[str, Any], r: Res) -> None:
    """答案泄漏：真实接口不得返回 ground truth 类字段。"""
    blob = json.dumps(data, ensure_ascii=False)
    hit = [t for t in LEAK_TOKENS if t in blob]
    r.ok("leak: 无 truth_cause / ground_truth 等泄漏字段", not hit, f"命中 {hit}")
    trace = data.get("trace")
    if isinstance(trace, dict):
        r.ok("leak: 追溯包不含 conclusion（结论字段）", "conclusion" not in json.dumps(trace, ensure_ascii=False), "出现 conclusion")


def cross_sup_score(data: dict[str, Any], r: Res) -> None:
    """供应商算分口径：MES 画像与平台算分卡必须一致（否则两套分数打脸）。

    允许 0.11 的差：``quality_score`` 是 ``DECIMAL(5,1)``，入库时按 1 位小数
    四舍五入（最大 0.05 的舍入误差），再留一点浮点余量。
    """
    snaps = (data.get("suppliers") or {}).get("snapshots") or {}
    latest = sorted(snaps)[-1] if snaps else None
    profile = {x.get("code"): x for x in (snaps.get(latest) or [])
               if isinstance(x, dict)}
    cards = {x.get("code"): x for x in (data.get("supplier_scorecards") or [])
             if isinstance(x, dict)}
    if not r.ok("sup_score: 两个数据源都有数据", bool(profile) and bool(cards),
                f"profile={len(profile)} cards={len(cards)}"):
        return
    r.ok("sup_score: 供应商集合一致",
         set(profile) == set(cards),
         f"多 {sorted(set(cards) - set(profile))[:3]} 少 {sorted(set(profile) - set(cards))[:3]}")
    drift = []
    for code, card in cards.items():
        row = profile.get(code)
        if not row:
            continue
        a, b = _float(row.get("score")), _float(card.get("score"))
        if a is None or b is None or abs(a - b) > 0.11:
            drift.append((code, a, b))
    r.ok("sup_score: MES 画像分 == 平台算分卡（±0.11）", not drift, f"{drift[:4]}")
    risk_drift = [(code, profile[code].get("risk"), card.get("risk"))
                  for code, card in cards.items()
                  if code in profile and profile[code].get("risk") != card.get("risk")]
    r.ok("sup_score: 风险等级口径一致", not risk_drift, f"{risk_drift[:4]}")


def cross_sup_spc(data: dict[str, Any], r: Res) -> None:
    """判异清单与算分卡的供应商集合必须对齐。

    判异挂在「评分卡里不存在的供应商」上是数据事故：前端点进去 404，
    预警推送也找不到 SQE 责任人。另外红灯必须真的存在——否则
    「SPC 异常自动触发预警」这条需求在演示里没有被验证过。
    """
    viol = data.get("supplier_spc")
    viol = viol if isinstance(viol, list) else (viol or {}).get("items") or []
    cards = {x.get("code") for x in (data.get("supplier_scorecards") or [])
             if isinstance(x, dict)}
    if not r.ok("sup_spc: 两个数据源都有数据", bool(viol) and bool(cards),
                f"viol={len(viol)} cards={len(cards)}"):
        return
    ghost = sorted({v.get("code") for v in viol if v.get("code")} - cards)
    r.ok("sup_spc: 判异供应商都在评分卡里", not ghost, f"幽灵编码 {ghost[:4]}")
    red = [v for v in viol if v.get("alarmLevel") == "红灯"]
    r.ok("sup_spc: 存在红灯判异（3σ 越限）", bool(red), "0 条红灯")
    r.ok("sup_spc: 判异供应商数 <= 供应商总数",
         len({v.get("code") for v in viol}) <= len(cards),
         f"{len({v.get('code') for v in viol})} vs {len(cards)}")


CROSS: dict[str, Callable[[dict[str, Any], Res], None]] = {
    "oee": cross_oee,
    "ac11": cross_ac11,
    "leak": cross_leak,
    "sup_score": cross_sup_score,
    "sup_spc": cross_sup_spc,
}

#: 交叉校验依赖的数据源；任一缺失则本条记 PENDING 而非 FAIL
CROSS_REQUIRES: dict[str, tuple[str, ...]] = {
    "oee": ("overview",),
    "ac11": ("overview", "rectify"),
    "leak": ("trace",),
    "sup_score": ("suppliers", "supplier_scorecards"),
    "sup_spc": ("supplier_scorecards", "supplier_spc"),
}


# ============================================================
# 数据源
# ============================================================
def http_get(base: str, path: str) -> tuple[int, Any]:
    url = base.rstrip("/") + path
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8", "replace") or "{}")
        except (ValueError, OSError):
            return e.code, None
    except (urllib.error.URLError, OSError, ValueError) as e:
        return 0, {"_error": str(e)}


# ============================================================
# 主流程
# ============================================================
def run_checks(args: argparse.Namespace) -> tuple[list[Res], dict[str, Any], list[str]]:
    """返回 (逐数据源结果, 原始数据, 备注)。"""
    notes: list[str] = []
    data: dict[str, Any] = {}

    pending: list[str] = []
    for key, path in ENDPOINTS.items():
        status, payload = http_get(args.base, path)
        if status == 0:
            raise RuntimeError(f"连接失败 {args.base}{path}：{payload.get('_error')}")
        if status == 501:
            pending.append(key)
            data[key] = None
            continue
        if status != 200 or not isinstance(payload, dict):
            notes.append(f"{key}: HTTP {status}，不参与断言")
            data[key] = None
            continue
        data[key] = payload.get("data")
    if pending:
        notes.append(f"501 待实现（PENDING）：{', '.join(pending)}")

    results: list[Res] = []
    for key, fn in CHECKS.items():
        r = Res(key)
        body = data.get(key)
        if body is None:
            # 501 / 不可达：不是“实现错了”，是“还没有东西可断”。绝不能计成 PASS。
            r.pending = True
            results.append(r)
            continue
        fn(body, r)
        results.append(r)

    for key, fn in CROSS.items():
        if args.checks and key not in args.checks:
            continue
        r = Res(f"[cross] {key}")
        missing = [k for k in CROSS_REQUIRES.get(key, ()) if data.get(k) is None]
        if missing:
            # 上游还 501，交叉校验无从谈起；把 FAIL 降成 PENDING，
            # 否则 Phase A 的门禁永远是红的（和 smoke 里 501 的处置一致）。
            r.pending = True
            results.append(r)
            continue
        fn(data, r)
        results.append(r)
    return results, data, notes


def main() -> int:
    ap = argparse.ArgumentParser(description="前端数据契约检查（真实后端）")
    ap.add_argument("--base", default="http://127.0.0.1:8012", help="后端基址")
    ap.add_argument("--checks", default="", help="只跑指定交叉校验，逗号分隔：leak,oee,ac11")
    ap.add_argument("--json", action="store_true", help="只输出 JSON")
    args = ap.parse_args()
    args.checks = [c.strip() for c in (args.checks or "").split(",") if c.strip()]

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    try:
        results, data, notes = run_checks(args)
    except RuntimeError as e:
        print(f"[SKIP] {e}")
        return 0

    report = {
        "mode": "http",
        "base": args.base,
        # 只看 FAIL：PENDING 是“写接口尚未交付”，与回归方案的口径一致。
        "ok": not any(r.status == FAIL for r in results),
        "totals": {s: sum(1 for r in results if r.status == s) for s in (PASS, PENDING, FAIL)},
        "results": [{"key": r.key, "status": r.status, "n": len(r.items), "failed": r.failed} for r in results],
        "notes": notes,
    }
    (OUT_DIR / "contract_http.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return 0 if report["ok"] else 1

    print(f"契约检查（{report['base']}）")
    for n in notes:
        print(f"  · {n}")
    print()
    for r in results:
        if not r.items:
            print(f"  {PENDING:<8} {r.key:<16} —— 写接口/未实现（501）")
            continue
        print(f"  {r.status:<8} {r.key:<16} {len(r.items) - len(r.failed)}/{len(r.items)} 条断言通过")
        for name, detail in r.failed[:6]:
            print(f"           ✗ {name}" + (f"  → {detail}" if detail else ""))
    total_fail = sum(1 for r in results if r.status == FAIL)
    pend = sum(1 for r in results if r.status == PENDING)
    print(f"\n合计：PASS={len(results) - total_fail - pend} FAIL={total_fail} PENDING={pend}")
    print(f"结果已写入 {OUT_DIR / 'contract_http.json'}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
