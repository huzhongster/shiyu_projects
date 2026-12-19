# -*- coding: utf-8 -*-
"""jac-supplier-quality :: scripts/main.py —— 涂料/化工供应商画像、风险分级与 IQC 核验。

数据来源（全部只读 MySQL ``jac_paint_mes``）
--------------------------------------------
``mes_supplier``            14 家涂料/化工供应商（T1×6 / T2×4 / T3×4）
``mes_supplier_profile``    周快照 42 行 = 14 家 × 3 期（10-26 / 11-02 / 11-09）
``mes_iqc_inspection``      来料检验 3,081 行，覆盖 14 家 / 20 个料号 / 1,106 批
``mes_material_bom``        56 行，含供应商与层级，用于算供应链暴露面
``mes_paint_process_spec``  56 个涂装参数点，用于把料号落到工序
``mes_paint_param_result``  仅用于给出"该工序历史 NOK 量"作为暴露量级参考

子命令
------
``scorecard``  最新快照打分卡（质量分/风险级/指标明细），支持 ``--snapshot`` ``--level`` ``--top``
``risk``       风险分级分布 + 跨期恶化识别（谁在哪一期掉档），支持 ``--min-drop``
``iqc``        来料检验合格率、涂料特性（施工黏度/固体分/细度/色差/附着力）与超差复核
``exposure``   供应商 → 料号 → 工序 → 参数点的暴露面，支持 ``--supplier``
``compare``    按层级（T1/T2/T3）或按期次聚合对比
``check``      口径自检（含 8 条真值断言）

设计要点
--------
1. **风险级是快照属性，不是质量分的纯函数。** 最新一期高 2 家（T1-003、T3-001）、
   中 1 家（T2-002）、低 11 家；低风险里也有 80.4 分的供应商，不能用分数区间反推。
2. **``rpn_avg`` 与 ``mes_fmea_failure_mode.rpn`` 不是一个量纲。** 前者是 1~5
   分制均值，后者是 S×O×D 的 96~280 整数。同名不同义，**永不比较、永不求和**。
3. **``mes_supplier_profile`` 无唯一键**，必须按 ``(supplier_code, snapshot_date)``
   取最新一期，直接 ``SELECT *`` 会拿到 42 行，把 14 家算成 42 家。
4. **IQC 的 ``actual_val`` 是 VARCHAR**：数值项（施工黏度/固体分/细度）可抠数，
   色差/外观/附着力是"合格/不合格"文本，不能参与数值超差计算。
5. **S1 的 58s 是故事线真值，不在 IQC 表里。** IQC 施工黏度实测最高 52.5s；
   GT-01 的"色漆批次施工黏度 58s（上限 55s）"来自 `poc_ground_truth`，
   引用时必须注明是故事线真值，不能伪造一条 IQC 记录。
"""

from __future__ import annotations

import sys
import pathlib

_p = pathlib.Path(__file__).resolve()
for _up in _p.parents:
    if (_up / "dict").is_dir() and (_up / "skills" / "_shared").is_dir():
        sys.path.insert(0, str(_up / "skills" / "_shared"))
        sys.path.insert(0, str(_up))
        break

import argparse  # noqa: E402
import re  # noqa: E402
from collections import Counter, defaultdict  # noqa: E402

import jac_cli  # noqa: E402
import jac_db  # noqa: E402

T_SUP = "mes_supplier"
T_PROF = "mes_supplier_profile"
T_IQC = "mes_iqc_inspection"
T_BOM = "mes_material_bom"
T_SPEC = "mes_paint_process_spec"
T_PARAM = "mes_paint_param_result"

EXPECT_SUPPLIERS = 14
EXPECT_PROFILE_ROWS = 42
EXPECT_IQC_ROWS = 3_081
EXPECT_BOM_ROWS = 56
EXPECT_PERIODS = 3
EXPECT_LATEST_SNAPSHOT = "2026-11-09"

# 风险级排序用（越前越危险）
RISK_ORDER = ("高", "中", "低")

# 跨期恶化的信号字段与跃升阈值。噪声天花板：abnormal_freq 0~9、spc 0~15、
# vin 0~24；取 +4/+5/+5 能稳定识别 11-02 的 T1-003 / T2-002，又不会被随机漂移触发。
SIGNAL_FIELDS = ("abnormal_freq", "spc_rel_count", "vin_count")
SIGNAL_JUMPS = {"abnormal_freq": 4, "spc_rel_count": 5, "vin_count": 5}

#: 涂料/化工关键特性（IQC 检验项里真实存在的名字）。
PAINT_CHARACTERISTICS = ("施工黏度", "固体分", "细度", "色差", "密封胶附着力")

#: 料号前缀 → 涂装工序代码。BOM-AUX 是密封胶/过滤材料，分别落到质检与面漆。
MATERIAL_PROCESS = {
    "BOM-PT": "PT", "BOM-ED": "ED", "BOM-ZT": "ZT", "BOM-MQ": "MQ",
    "BOM-TS": "TS", "BOM-AUX-001": "QC", "BOM-AUX-002": "MQ",
    "BOM-PAINT": None,
}

RE_SPACE = re.compile(r"\s+")
RE_NUM = re.compile(r"-?\d+(?:\.\d+)?")


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def _r(x, n=4):
    try:
        if x is None:
            return None
        return round(float(x), n)
    except (TypeError, ValueError):
        return None


def _norm(s):
    """去掉全部空白，用于跨表名称比对；不要用在 inspect_item 上。"""
    return RE_SPACE.sub("", s or "")


def _num(s):
    """从 ``actual_val`` 这类 VARCHAR 里抠数；"合格"返回 None。"""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    m = RE_NUM.search(str(s))
    return float(m.group(0)) if m else None


def _pct(part, total):
    if not total:
        return None
    return _r(float(part) / float(total) * 100, 2)


# ---------------------------------------------------------------------------
# 取数
# ---------------------------------------------------------------------------
def _suppliers():
    return jac_db.query(
        "SELECT supplier_code, supplier_name, short_name, level_code, supply_cat, "
        "location, certification, access_status, access_level, annual_score "
        "FROM mes_supplier ORDER BY supplier_code", limit=None)


def _profile_rows():
    return jac_db.query(
        "SELECT supplier_code, supplier_name, level_code, abnormal_freq, spc_rel_count, "
        "vin_count, unplanned_stop_min, rpn_avg, quality_score, risk_level, snapshot_date "
        "FROM mes_supplier_profile ORDER BY snapshot_date, supplier_code", limit=None)


def _latest_profile():
    """按 ``(supplier_code, snapshot_date)`` 取每家最新一期。表无唯一键，必须去重。"""
    rows = _profile_rows()
    best = {}
    for r in rows:
        cur = best.get(r["supplier_code"])
        if cur is None or r["snapshot_date"] >= cur["snapshot_date"]:
            best[r["supplier_code"]] = r
    return sorted(best.values(), key=lambda r: (RISK_ORDER.index(r["risk_level"])
                                                if r["risk_level"] in RISK_ORDER else 9,
                                                r["quality_score"]))


def _bom():
    return jac_db.query(
        f"SELECT material_no, material_name, level_code, parent_no, supplier_code, "
        f"supplier_name, usage_per_car FROM {T_BOM} ORDER BY material_no", limit=None)


def _spec_points():
    return jac_db.query(
        f"SELECT point_id, process_code, process_name, param_name, criticality "
        f"FROM {T_SPEC} ORDER BY point_id", limit=None)


def _nok_by_point():
    rows = jac_db.query(
        f"SELECT point_id, COUNT(*) AS n FROM {T_PARAM} WHERE status_code='NOK' "
        f"GROUP BY point_id", limit=None)
    return {r["point_id"]: int(r["n"]) for r in rows}


def _iqc(batch=None, supplier=None):
    sql = (f"SELECT inspect_no, supplier_code, supplier_name, material_no, material_name, "
           f"batch_no, inspect_item, inspect_type, lot_size, sample_size, defect_qty, "
           f"standard_val, lower_limit, upper_limit, actual_val, judge_result, "
           f"disposition, repeat_flag, inspect_date FROM {T_IQC}")
    where, params = [], []
    if batch:
        where.append("batch_no=%s")
        params.append(batch)
    if supplier:
        where.append("(supplier_code=%s OR supplier_name LIKE %s)")
        params.extend([supplier, f"%{supplier}%"])
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY batch_no, material_no, inspect_item"
    return jac_db.query(sql, params or None, limit=None)


# ---------------------------------------------------------------------------
# 供应链暴露面：料号 → 工序 → 参数点
# ---------------------------------------------------------------------------
def _process_of_material(material_no):
    no = str(material_no or "")
    if no in MATERIAL_PROCESS:
        return MATERIAL_PROCESS[no]
    for prefix in ("BOM-PT", "BOM-ED", "BOM-ZT", "BOM-MQ", "BOM-TS"):
        if no.startswith(prefix):
            return prefix.replace("BOM-", "")
    if no.startswith("BOM-AUX"):
        return "QC"
    return None


def _exposure_data(supplier_code=None):
    bom = _bom()
    sups = {s["supplier_code"]: s for s in _suppliers()}
    points = defaultdict(list)
    for p in _spec_points():
        points[p["process_code"]].append(p)
    nok = _nok_by_point()

    targets = ([supplier_code] if supplier_code
               else sorted({r["supplier_code"] for r in bom if r["supplier_code"]}))
    out = []
    for code in targets:
        mats = [r for r in bom if r["supplier_code"] == code]
        if not mats:
            out.append({
                "supplier_code": code,
                "supplier_name": (sups.get(code) or {}).get("supplier_name"),
                "level_code": (sups.get(code) or {}).get("level_code"),
                "materials": [], "process_codes": [], "points": [],
                "n_points": 0, "nok_rows_to_date": 0,
                "note": "该供应商在 mes_material_bom 中没有任何料号，无法计算工序暴露面",
            })
            continue
        procs = sorted({_process_of_material(m["material_no"]) for m in mats
                        if _process_of_material(m["material_no"])})
        point_ids = sorted({p["point_id"] for proc in procs for p in points.get(proc, [])})
        crit = Counter(p["criticality"] for proc in procs for p in points.get(proc, []))
        out.append({
            "supplier_code": code,
            "supplier_name": (sups.get(code) or {}).get("supplier_name"),
            "level_code": (sups.get(code) or {}).get("level_code"),
            "materials": [{
                "material_no": m["material_no"],
                "material_name": m["material_name"],
                "level_code": m["level_code"],
                "parent_no": m["parent_no"],
                "usage_per_car": _r(m["usage_per_car"], 3),
                "process_code": _process_of_material(m["material_no"]),
            } for m in mats],
            "process_codes": procs,
            "points": point_ids,
            "n_points": len(point_ids),
            "criticality_mix": dict(crit),
            "nok_rows_to_date": sum(nok.get(p, 0) for p in point_ids),
            "note": ("nok_rows_to_date 是该工序**全窗口历史** NOK 行数，"
                     "不是这家供应商造成的量，不能作为归因证据"),
        })
    return out


# ---------------------------------------------------------------------------
# 子命令：scorecard
# ---------------------------------------------------------------------------
def _scorecard_data(args):
    rows = _latest_profile()
    snapshot = EXPECT_LATEST_SNAPSHOT
    if args.snapshot:
        rows = [r for r in rows if str(r["snapshot_date"]) == args.snapshot]
        snapshot = args.snapshot
    else:
        if rows:
            snapshot = str(max(r["snapshot_date"] for r in rows))
    if args.level:
        rows = [r for r in rows if r["level_code"] == args.level]

    bom = _bom()
    mat_by_sup = defaultdict(list)
    for m in bom:
        mat_by_sup[m["supplier_code"]].append(m["material_no"])
    iqc_rows = _iqc()
    iqc_by_sup = defaultdict(lambda: [0, 0])  # n, bad
    for r in iqc_rows:
        code = r.get("supplier_code")
        iqc_by_sup[code][0] += 1
        if r["judge_result"] == "不合格":
            iqc_by_sup[code][1] += 1
    sup_meta = {s["supplier_code"]: s for s in _suppliers()}

    cards = []
    for r in rows:
        code = r["supplier_code"]
        n_iqc, n_bad = iqc_by_sup.get(code, [0, 0])
        cards.append({
            "supplier_code": code,
            "supplier_name": r["supplier_name"],
            "level_code": r["level_code"],
            "supply_cat": (sup_meta.get(code) or {}).get("supply_cat"),
            "quality_score": _r(r["quality_score"], 1),
            "risk_level": r["risk_level"],
            "metrics": {
                "abnormal_freq": int(r["abnormal_freq"]),
                "spc_rel_count": int(r["spc_rel_count"]),
                "vin_count": int(r["vin_count"]),
                "unplanned_stop_min": int(r["unplanned_stop_min"]),
                "rpn_avg": _r(r["rpn_avg"], 2),
            },
            "n_bom_materials": len(mat_by_sup.get(code, [])),
            "n_iqc_rows": n_iqc,
            "iqc_pass_rate_pct": _pct(n_iqc - n_bad, n_iqc),
        })
    cards.sort(key=lambda c: (RISK_ORDER.index(c["risk_level"])
                              if c["risk_level"] in RISK_ORDER else 9,
                              c["quality_score"]))
    if args.top:
        cards = cards[:args.top]

    dist = Counter(c["risk_level"] for c in cards)
    return {
        "snapshot_date": snapshot,
        "n_suppliers": len(cards),
        "risk_distribution": {k: dist.get(k, 0) for k in RISK_ORDER},
        "level_distribution": dict(sorted(Counter(c["level_code"] for c in cards).items())),
        "score_range": {
            "min": _r(min((c["quality_score"] for c in cards), default=None), 1),
            "max": _r(max((c["quality_score"] for c in cards), default=None), 1),
        },
        "flags": {
            "high_risk": [{"supplier_code": c["supplier_code"],
                           "supplier_name": c["supplier_name"],
                           "quality_score": c["quality_score"],
                           "supply_cat": c["supply_cat"]}
                          for c in cards if c["risk_level"] == "高"],
            "no_bom_link": sorted(c["supplier_code"] for c in cards if c["n_bom_materials"] == 0),
            "no_iqc_cover": sorted(c["supplier_code"] for c in cards if c["n_iqc_rows"] == 0),
        },
        "cards": cards,
        "caveats": [
            "risk_level 是画像快照属性，不能由 quality_score 单独推出",
            "rpn_avg 是 1~5 分制均值，与 mes_fmea_failure_mode.rpn（S×O×D）不同量纲",
            "n_iqc_rows 为 0 表示该供应商没有来料检验记录，不代表来料质量好",
        ],
    }


def _scorecard(args):
    return jac_cli.ok(_scorecard_data(args))


# ---------------------------------------------------------------------------
# 子命令：risk
# ---------------------------------------------------------------------------
def _risk_data(args):
    rows = _profile_rows()
    periods = sorted({str(r["snapshot_date"]) for r in rows})
    by_sup = defaultdict(dict)
    for r in rows:
        by_sup[r["supplier_code"]][str(r["snapshot_date"])] = r

    escalations, score_drops = [], []
    for code, series in sorted(by_sup.items()):
        dates = sorted(series)
        for i in range(1, len(dates)):
            prev, cur = series[dates[i - 1]], series[dates[i]]
            drop = _r(prev["quality_score"] - cur["quality_score"], 1) or 0.0
            up = (RISK_ORDER.index(cur["risk_level"]) < RISK_ORDER.index(prev["risk_level"])
                  if (cur["risk_level"] in RISK_ORDER and prev["risk_level"] in RISK_ORDER)
                  else False)
            jumps = {
                k: [int(prev[k]), int(cur[k])]
                for k in SIGNAL_FIELDS
                if int(cur[k]) - int(prev[k]) >= SIGNAL_JUMPS[k]
            }
            item = {
                "supplier_code": code,
                "supplier_name": cur["supplier_name"],
                "level_code": cur["level_code"],
                "from_snapshot": dates[i - 1],
                "to_snapshot": dates[i],
                "score_from": _r(prev["quality_score"], 1),
                "score_to": _r(cur["quality_score"], 1),
                "score_drop": drop,
                "risk_from": prev["risk_level"],
                "risk_to": cur["risk_level"],
                "risk_escalated": up,
                "drivers": {k: [int(prev[k]), int(cur[k])] for k in SIGNAL_FIELDS},
                "signal_jumps": jumps,
                "severity": "signal" if jumps else ("level_only" if up else "score_only"),
            }
            # 恶化判据是**运营指标跃升**，不是质量分下滑：
            # T1-003 在 11-02 期质量分 83.8→71.3 明显下滑，但真正有诊断力的是
            # spc 0→8、vin 1→12、停机 6→22；T2-002 则是 0→15 / 3→24。
            if up or jumps:
                escalations.append(item)
            elif drop >= args.min_drop:
                score_drops.append(item)

    dist_by_period = []
    for p in periods:
        c = Counter(by_sup[s][p]["risk_level"] for s in by_sup if p in by_sup[s])
        dist_by_period.append({
            "snapshot_date": p,
            "n": sum(c.values()),
            **{k: c.get(k, 0) for k in RISK_ORDER},
        })

    return {
        "periods": periods,
        "n_suppliers": len(by_sup),
        "risk_distribution_by_period": dist_by_period,
        "n_escalations": len(escalations),
        "n_signal_escalations": sum(1 for e in escalations if e["severity"] == "signal"),
        "escalations": sorted(escalations,
                              key=lambda x: (x["severity"] != "signal", x["to_snapshot"],
                                             x["supplier_code"])),
        "score_only_drops": sorted(score_drops, key=lambda x: -x["score_drop"]),
        "rule": {
            "observed": "风险级来自 mes_supplier_profile.risk_level；"
                        "高=人工/规则给定，不由分数区间反推",
            "escalation": {"any_signal_jump": SIGNAL_JUMPS,
                           "or_risk_level_upgraded": True,
                           "note": "质量分下滑只作参考，不单独判为恶化"},
        },
        "caveats": [
            "跨期恶化只说明指标变了，不等于已经确认外部原因",
            "severity=signal 才是有运营指标支撑的恶化；level_only 只是风险级跳档",
            "11-02 期 T1-003（色漆）与 T2-002（颜料/色浆）同步出现 SPC/VIN/停机跃升，"
            "前者是 T1 涂料厂，后者是其上游 T2 颜料厂，存在供应链传导关系",
            "11-09 期没有新的 signal 级恶化，不要把随机漂移当趋势",
        ],
    }


def _risk(args):
    return jac_cli.ok(_risk_data(args))


# ---------------------------------------------------------------------------
# 子命令：iqc
# ---------------------------------------------------------------------------
def _iqc_data(args):
    rows = _iqc(batch=args.batch, supplier=args.supplier)
    if not rows:
        return {
            "n_rows": 0,
            "rows": [],
            "problems": [{"kind": "empty", "msg": "没有匹配的来料检验记录"}],
        }

    by_item = defaultdict(lambda: {"n": 0, "bad": 0, "numeric": [], "lo": None, "hi": None})
    by_batch = defaultdict(lambda: {"n": 0, "bad": 0, "date": None})
    by_supplier = defaultdict(lambda: {"n": 0, "bad": 0, "name": None})
    fails = []
    for r in rows:
        item, batch, code = r["inspect_item"], r["batch_no"], r["supplier_code"]
        by_item[item]["n"] += 1
        by_batch[batch]["n"] += 1
        by_batch[batch]["date"] = str(r["inspect_date"])
        by_supplier[code]["n"] += 1
        by_supplier[code]["name"] = r["supplier_name"]
        av = _num(r["actual_val"])
        if av is not None:
            by_item[item]["numeric"].append(av)
            lo, hi = _num(r["lower_limit"]), _num(r["upper_limit"])
            if lo is not None:
                by_item[item]["lo"] = lo if by_item[item]["lo"] is None else min(by_item[item]["lo"], lo)
            if hi is not None:
                by_item[item]["hi"] = hi if by_item[item]["hi"] is None else max(by_item[item]["hi"], hi)
        if r["judge_result"] == "不合格":
            by_item[item]["bad"] += 1
            by_batch[batch]["bad"] += 1
            by_supplier[code]["bad"] += 1
            lo, hi = _num(r["lower_limit"]), _num(r["upper_limit"])
            dev = None
            if av is not None and hi is not None and av > hi:
                dev = {"side": "upper", "limit": _r(hi, 3), "actual": _r(av, 3),
                       "excess": _r(av - hi, 3)}
            elif av is not None and lo is not None and av < lo:
                dev = {"side": "lower", "limit": _r(lo, 3), "actual": _r(av, 3),
                       "shortfall": _r(lo - av, 3)}
            fails.append({
                "inspect_no": r["inspect_no"],
                "supplier_code": code,
                "supplier_name": r["supplier_name"],
                "material_no": r["material_no"],
                "material_name": r["material_name"],
                "batch_no": batch,
                "inspect_item": item,
                "standard_val": r["standard_val"],
                "lower_limit": r["lower_limit"],
                "upper_limit": r["upper_limit"],
                "actual_val": r["actual_val"],
                "disposition": r["disposition"],
                "repeat_flag": int(r["repeat_flag"] or 0),
                "inspect_date": str(r["inspect_date"]),
                "deviation": dev,
            })

    def _pack_item(v):
        nums = v["numeric"]
        return {
            "n": v["n"], "bad": v["bad"],
            "pass_rate_pct": _pct(v["n"] - v["bad"], v["n"]),
            "numeric_n": len(nums),
            "min": _r(min(nums)) if nums else None,
            "max": _r(max(nums)) if nums else None,
            "lsl": v["lo"], "usl": v["hi"],
        }

    total = len(rows)
    bad = len(fails)
    characteristics = {k: _pack_item(v) for k, v in sorted(by_item.items())
                       if k in PAINT_CHARACTERISTICS}
    return {
        "n_rows": total,
        "n_bad": bad,
        "pass_rate_pct": _pct(total - bad, total),
        "scope": {
            "suppliers": sorted({r["supplier_name"] for r in rows}),
            "n_suppliers": len({r["supplier_code"] for r in rows}),
            "n_batches": len({r["batch_no"] for r in rows}),
            "materials": sorted({r["material_no"] for r in rows}),
            "items": sorted({r["inspect_item"] for r in rows}),
            "date_range": [str(min(r["inspect_date"] for r in rows)),
                           str(max(r["inspect_date"] for r in rows))],
        },
        "by_item": {k: _pack_item(v) for k, v in sorted(by_item.items())},
        "paint_characteristics": characteristics,
        "by_supplier": {k: {**v, "pass_rate_pct": _pct(v["n"] - v["bad"], v["n"])}
                        for k, v in sorted(by_supplier.items())},
        "by_batch": {k: {**v, "pass_rate_pct": _pct(v["n"] - v["bad"], v["n"])}
                     for k, v in sorted(by_batch.items())},
        "failures": fails[: max(1, int(args.limit or 50))],
        "n_failures_returned": min(len(fails), max(1, int(args.limit or 50))),
        "caveats": [
            "IQC 覆盖 14 家涂料/化工供应商、20 个料号、1,106 个批次",
            "色差/外观/附着力等检验项的 actual_val 是『合格/不合格』文本，"
            "不参与数值超差计算",
            "施工黏度实测最高 52.5s；GT-01 的 58s 是故事线真值，不在 IQC 表里",
            "repeat_flag=1 表示加严复检，不能与首次检验混算合格率",
        ],
    }


def _iqc_cmd(args):
    return jac_cli.ok(_iqc_data(args))


# ---------------------------------------------------------------------------
# 子命令：exposure
# ---------------------------------------------------------------------------
def _exposure(args):
    data = _exposure_data(args.supplier)
    if not data:
        return jac_cli.fail(f"没有找到供应商 {args.supplier!r} 的料号",
                            kind="not_found",
                            hint="先跑 scorecard 看有哪些 supplier_code")
    return jac_cli.ok({
        "n_suppliers": len(data),
        "total_points": sum(d["n_points"] for d in data),
        "suppliers": data,
        "caveats": [
            "料号→工序的映射按 BOM 料号前缀推导（BOM-ED/ZT/MQ/TS/PT/AUX），"
            "不是源数据明示的对照表",
            "同一参数点可能被多家供应商的料号覆盖，total_points 不能当去重后的点数",
            "nok_rows_to_date 是工序历史 NOK 总量，不是供应商责任量",
        ],
    })


# ---------------------------------------------------------------------------
# 子命令：compare
# ---------------------------------------------------------------------------
def _compare_data(args):
    rows = _profile_rows()
    if args.by == "snapshot":
        keyf = lambda r: str(r["snapshot_date"])  # noqa: E731
    else:
        keyf = lambda r: r["level_code"]  # noqa: E731

    buckets = defaultdict(list)
    for r in rows:
        buckets[keyf(r)].append(r)

    out = []
    for k in sorted(buckets):
        rs = buckets[k]
        n = len(rs)
        out.append({
            "key": k,
            "n": n,
            "score_avg": _r(sum(float(r["quality_score"]) for r in rs) / n, 2),
            "score_min": _r(min(float(r["quality_score"]) for r in rs), 1),
            "score_max": _r(max(float(r["quality_score"]) for r in rs), 1),
            "risk": {rk: sum(1 for r in rs if r["risk_level"] == rk) for rk in RISK_ORDER},
            "abnormal_freq_avg": _r(sum(int(r["abnormal_freq"]) for r in rs) / n, 2),
            "vin_count_sum": sum(int(r["vin_count"]) for r in rs),
            "stop_min_avg": _r(sum(int(r["unplanned_stop_min"]) for r in rs) / n, 2),
            "rpn_avg": _r(sum(float(r["rpn_avg"]) for r in rs) / n, 2),
        })

    return {
        "by": "snapshot_date" if args.by == "snapshot" else "level_code",
        "n_rows": len(rows),
        "buckets": out,
        "note": ("按期次对比时每格是 14 家；按层级对比时每格是该层级在 3 期的行数，"
                 "口径不同不可横比"),
    }


def _compare(args):
    return jac_cli.ok(_compare_data(args))


# ---------------------------------------------------------------------------
# 子命令：check
# ---------------------------------------------------------------------------
def _check_data(args):
    problems, warnings, facts = [], [], {}

    n_sup = jac_db.scalar(f"SELECT COUNT(*) FROM {T_SUP}") or 0
    n_prof = jac_db.scalar(f"SELECT COUNT(*) FROM {T_PROF}") or 0
    n_iqc = jac_db.scalar(f"SELECT COUNT(*) FROM {T_IQC}") or 0
    n_bom = jac_db.scalar(f"SELECT COUNT(*) FROM {T_BOM}") or 0
    facts["counts"] = {"supplier": n_sup, "profile": n_prof, "iqc": n_iqc, "bom": n_bom}
    if n_sup != EXPECT_SUPPLIERS:
        problems.append({"kind": "count", "msg": f"{T_SUP} 期望 {EXPECT_SUPPLIERS} 行，实际 {n_sup}"})
    if n_prof != EXPECT_PROFILE_ROWS:
        problems.append({"kind": "count", "msg": f"{T_PROF} 期望 {EXPECT_PROFILE_ROWS} 行，实际 {n_prof}"})
    if n_iqc != EXPECT_IQC_ROWS:
        problems.append({"kind": "count", "msg": f"{T_IQC} 期望 {EXPECT_IQC_ROWS} 行，实际 {n_iqc}"})
    if n_bom != EXPECT_BOM_ROWS:
        problems.append({"kind": "count", "msg": f"{T_BOM} 期望 {EXPECT_BOM_ROWS} 行，实际 {n_bom}"})

    # 每家每期只有一行（去重口径正确性）
    dup = jac_db.query(
        f"SELECT supplier_code, snapshot_date, COUNT(*) AS n FROM {T_PROF} "
        f"GROUP BY supplier_code, snapshot_date HAVING n > 1", limit=None)
    if dup:
        problems.append({"kind": "dup", "msg": f"{T_PROF} 存在重复 (supplier_code, snapshot_date)",
                         "rows": dup})
    periods = sorted({str(r["snapshot_date"]) for r in _profile_rows()})
    facts["n_periods"] = len(periods)
    if len(periods) != EXPECT_PERIODS:
        problems.append({"kind": "periods", "msg": f"快照期数期望 {EXPECT_PERIODS}，实际 {len(periods)}"})

    latest = _latest_profile()
    facts["latest_snapshot"] = max((str(r["snapshot_date"]) for r in latest), default=None)
    if facts["latest_snapshot"] != EXPECT_LATEST_SNAPSHOT:
        problems.append({"kind": "snapshot",
                         "msg": f"最新快照期望 {EXPECT_LATEST_SNAPSHOT}，实际 {facts['latest_snapshot']}"})
    if len(latest) != n_sup:
        problems.append({"kind": "dedupe",
                         "msg": f"最新快照应有 {n_sup} 家，实际 {len(latest)}"})

    dist = Counter(r["risk_level"] for r in latest)
    facts["risk_distribution_latest"] = {k: dist.get(k, 0) for k in RISK_ORDER}
    if facts["risk_distribution_latest"] != {"高": 2, "中": 1, "低": 11}:
        problems.append({"kind": "risk",
                         "msg": f"最新风险分布 {facts['risk_distribution_latest']} ≠ 高2/中1/低11"})

    # SQ-01：T1-003 最新 67.4 / 高；T2-002 77.6 / 中
    by_code = {r["supplier_code"]: r for r in latest}
    for code, score, risk in (("SUP-T1-003", 67.4, "高"), ("SUP-T2-002", 77.6, "中")):
        r = by_code.get(code)
        facts[f"SQ-01-{code}"] = {"quality_score": _r(r["quality_score"], 1) if r else None,
                                  "risk_level": r["risk_level"] if r else None}
        if not r:
            problems.append({"kind": "missing", "msg": f"缺少 {code}"})
        elif abs(float(r["quality_score"]) - score) > 0.05 or r["risk_level"] != risk:
            problems.append({"kind": "assert", "id": "SQ-01",
                             "msg": f"{code} 期望 {score}/{risk}，实际 {r['quality_score']}/{r['risk_level']}"})

    # SQ-02：11-02 期 T1-003 与上游 T2-002 同步运营指标跃升
    esc = {e["supplier_code"]: e for e in
           _risk_data(argparse.Namespace(min_drop=5.0))["escalations"]}
    facts["SQ-02"] = {c: {"period": esc[c]["to_snapshot"],
                          "score": [esc[c]["score_from"], esc[c]["score_to"]],
                          "jumps": esc[c]["signal_jumps"]}
                      for c in ("SUP-T1-003", "SUP-T2-002") if c in esc}
    for c in ("SUP-T1-003", "SUP-T2-002"):
        if c not in esc:
            problems.append({"kind": "assert", "id": "SQ-02",
                             "msg": f"{c} 在 11-02 期未识别到指标跃升"})
        elif esc[c]["to_snapshot"] != "2026-11-02":
            problems.append({"kind": "assert", "id": "SQ-02",
                             "msg": f"{c} 恶化期次期望 2026-11-02，实际 {esc[c]['to_snapshot']}"})
        elif not esc[c]["signal_jumps"]:
            problems.append({"kind": "assert", "id": "SQ-02",
                             "msg": f"{c} 被判恶化但没有任何信号字段跃升"})

    # SQ-03：IQC 覆盖 14 家 / 20 料号 / 1,106 批 / 157 不合格
    iqc_all = _iqc_data(argparse.Namespace(batch=None, supplier=None, limit=50))
    facts["SQ-03"] = {"n_suppliers": iqc_all["scope"]["n_suppliers"],
                      "n_materials": len(iqc_all["scope"]["materials"]),
                      "n_batches": iqc_all["scope"]["n_batches"],
                      "n_bad": iqc_all["n_bad"]}
    if (iqc_all["scope"]["n_suppliers"], len(iqc_all["scope"]["materials"]),
            iqc_all["scope"]["n_batches"], iqc_all["n_bad"]) != (14, 20, 1106, 157):
        problems.append({"kind": "assert", "id": "SQ-03",
                         "msg": f"IQC 覆盖/不合格数变化：{facts['SQ-03']}"})

    # SQ-04：关键涂料特性的不合格行数与数值范围
    chars = iqc_all["paint_characteristics"]
    facts["SQ-04"] = {k: {"n": v["n"], "bad": v["bad"],
                          "min": v["min"], "max": v["max"]}
                      for k, v in chars.items()}
    expected_chars = {"施工黏度": (79, 4, 41.0, 52.5),
                      "固体分": (79, 4, 48.8, 51.16),
                      "细度": (79, 4, 9.42, 10.69),
                      "色差": (1185, 60, None, None),
                      "密封胶附着力": (79, 1, None, None)}
    for item, (n, bad, mn, mx) in expected_chars.items():
        v = chars.get(item)
        if not v:
            problems.append({"kind": "assert", "id": "SQ-04", "msg": f"缺少检验项 {item}"})
            continue
        if v["n"] != n or v["bad"] != bad:
            problems.append({"kind": "assert", "id": "SQ-04",
                             "msg": f"{item} 期望 n={n}/bad={bad}，实际 n={v['n']}/bad={v['bad']}"})
        if mn is not None and (v["min"] is None or abs(v["min"] - mn) > 0.02):
            problems.append({"kind": "assert", "id": "SQ-04",
                             "msg": f"{item} 最小值 {v['min']} ≠ {mn}"})
        if mx is not None and (v["max"] is None or abs(v["max"] - mx) > 0.02):
            problems.append({"kind": "assert", "id": "SQ-04",
                             "msg": f"{item} 最大值 {v['max']} ≠ {mx}"})

    # SQ-05：14 家供应商都有 BOM 料号
    bom_sups = {r["supplier_code"] for r in _bom()}
    orphan = sorted({s["supplier_code"] for s in _suppliers()} - bom_sups)
    facts["SQ-05"] = orphan
    if orphan:
        problems.append({"kind": "assert", "id": "SQ-05",
                         "msg": f"有 {len(orphan)} 家供应商没有 BOM 料号：{orphan}"})

    # SQ-06：BOM 层级 T1 10 / T2 28 / T3 18，父件全部存在
    levels = {r["level_code"]: int(r["n"]) for r in jac_db.query(
        f"SELECT level_code, COUNT(*) AS n FROM {T_BOM} GROUP BY level_code", limit=None)}
    orphan_parent = int(jac_db.scalar(
        f"SELECT COUNT(*) FROM {T_BOM} c WHERE c.parent_no IS NOT NULL "
        f"AND c.parent_no NOT IN (SELECT material_no FROM {T_BOM})") or 0)
    facts["SQ-06"] = {"levels": levels, "orphan_parent": orphan_parent}
    if levels != {"T1": 10, "T2": 28, "T3": 18} or orphan_parent:
        problems.append({"kind": "assert", "id": "SQ-06",
                         "msg": f"BOM 层级/断链变化：{facts['SQ-06']}"})

    # SQ-07：S1 故事线的批次-供应商链（图谱/MySQL 对齐口径）
    s1 = jac_db.query_one(
        f"SELECT COUNT(*) AS n, COUNT(DISTINCT vin) AS v FROM {T_PARAM} "
        "WHERE batch_no = 'LOT-MQ-2610-B' AND point_id IN ('MQ-01','MQ-03','MQ-06') "
        "AND status_code = 'NOK'")
    facts["SQ-07"] = {"lot": "LOT-MQ-2610-B", "nok_rows": int(s1["n"]),
                      "n_vin": int(s1["v"]), "truth_supplier": "SUP-T2-002"}
    if int(s1["n"]) != 72 or int(s1["v"]) != 24:
        problems.append({"kind": "assert", "id": "SQ-07",
                         "msg": f"LOT-MQ-2610-B MQ-01/03/06 NOK 期望 72 条/24 台，"
                                f"实际 {s1['n']} 条/{s1['v']} 台"})

    # SQ-08：质量分与风险级不是单调关系（低风险里存在 <85 分）
    low_below = jac_db.query(
        f"SELECT supplier_code, quality_score FROM {T_PROF} "
        "WHERE risk_level='低' AND quality_score < 85", limit=None)
    facts["SQ-08"] = {"low_below_85": len(low_below), "sample": low_below[:5]}
    if not low_below:
        warnings.append({"kind": "rule",
                         "msg": "低风险已全部 >=85 分，SKILL.md 的『风险级不是分数函数』需复核"})

    return {
        "status": "ok" if not problems else "error",
        "problems": problems,
        "warnings": warnings,
        "facts": facts,
    }


def _check(args):
    return jac_cli.ok(_check_data(args))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser():
    parser = jac_cli.build_parser("江淮涂装车间涂料/化工供应商质量画像与来料检验核验",
                                  with_common=False)
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    p = sub.add_parser("scorecard", parents=[jac_cli.common_parent()],
                       help="最新快照供应商打分卡")
    p.add_argument("--snapshot", help="指定快照日 YYYY-MM-DD，默认最新一期")
    p.add_argument("--level", choices=["T1", "T2", "T3"], help="只看某一层级")
    p.add_argument("--top", type=int, default=0, help="只看最危险的 N 家")
    p.set_defaults(func=_scorecard)

    p = sub.add_parser("risk", parents=[jac_cli.common_parent()],
                       help="风险分布与跨期恶化识别")
    p.add_argument("--min-drop", type=float, default=5.0,
                   help="质量分下降超过该阈值即视为恶化，默认 5")
    p.set_defaults(func=_risk)

    p = sub.add_parser("iqc", parents=[jac_cli.common_parent()],
                       help="来料检验合格率、涂料特性与超差复核")
    p.add_argument("--batch", help="只看某个批次，如 T1-003-1103")
    p.add_argument("--supplier", help="按供应商编码或名称过滤")
    p.set_defaults(func=_iqc_cmd)

    p = sub.add_parser("exposure", parents=[jac_cli.common_parent()],
                       help="供应商→料号→工序→参数点暴露面")
    p.add_argument("--supplier", help="供应商编码，如 SUP-T2-002；不给则列出全部")
    p.set_defaults(func=_exposure)

    p = sub.add_parser("compare", parents=[jac_cli.common_parent()],
                       help="按层级或期次聚合对比")
    p.add_argument("--by", choices=["level", "snapshot"], default="level")
    p.set_defaults(func=_compare)

    p = sub.add_parser("check", parents=[jac_cli.common_parent()],
                       help="口径自检")
    p.set_defaults(func=_check)

    return parser


def run(args):
    handler = getattr(args, "func", None)
    if handler is None:
        return jac_cli.fail(f"未知子命令 {getattr(args, 'cmd', None)!r}",
                            kind="bad_input",
                            hint="可用子命令：scorecard / risk / iqc / exposure / compare / check")
    return handler(args)


def main(argv=None):
    return jac_cli.main(run, description=__doc__, argv=argv, parser=build_parser())


if __name__ == "__main__":
    # 让 --help 按 argparse 惯例以 0 退出（jac_cli.main 会把 help 的 0 映射成 2）
    if any(a in ("-h", "--help") for a in sys.argv[1:]):
        build_parser().parse_args(sys.argv[1:])
    raise SystemExit(main())
