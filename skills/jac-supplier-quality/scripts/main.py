# -*- coding: utf-8 -*-
"""jac-supplier-quality :: scripts/main.py —— 供应商质量画像、风险分级与来料检验核验。

数据来源（全部只读 MySQL ``jac_poc_mes``）
------------------------------------------
``mes_supplier``            14 家供应商主数据（T1×6 / T2×4 / T3×4）
``mes_supplier_profile``    周快照 42 行 = 14 家 × 3 期（10-26 / 11-02 / 11-09）
``mes_iqc_inspection``      来料检验 60 行 = 5 批次 × 4 料号 × 3 检验项
``mes_material_bom``        56 行，含 ``supplier_code``，用于算供应链暴露面
``mes_process_route``       56 个拧紧点位，用于把料号落到工序
``mes_tightening_result``   仅用于给出"该工序历史 NOK 量"作为暴露量级参考

子命令
------
``scorecard``  最新快照打分卡（质量分/风险级/指标明细），支持 ``--snapshot`` ``--level`` ``--top``
``risk``       风险分级分布 + 跨期恶化识别（谁在哪一期掉档），支持 ``--min-drop``
``iqc``        来料检验合格率、超差实测值复核，支持 ``--batch`` ``--supplier``
``exposure``   供应商 → 料号 → 工序 → 点位的暴露面，支持 ``--supplier``
``compare``    按层级（T1/T2/T3）或按期次聚合对比
``check``      口径自检（含 8 条真值断言）

设计要点
--------
1. **风险级不是质量分的纯函数。**  生成规则里 ``低`` = ``quality_score >= 85``，
   ``中`` = 其余随机档，而 ``高`` **只能来自人工设定**（仅 ``SUP-T2-001`` 在 11-02 起
   被硬置为 ``高``）。所以任何"风险模型"都不能声称能复现 ``高``。
2. **``rpn_avg`` 与 ``mes_fmea_failure_mode.rpn`` 不是一个量纲。**  前者是 2.0~4.8
   的 1~5 分制均值，后者是 S×O×D 的 140~280 整数。同名不同义，**永不比较、永不求和**。
3. **``mes_supplier_profile`` 无唯一键**，必须按 ``(supplier_code, snapshot_date)`` 取
   最新一期，直接 ``SELECT *`` 会拿到 42 行，把 14 家算成 42 家。
4. **名字里有空格**：``mes_supplier`` 存在 ``'安徽华翔车门系统（模 拟）'`` 这类内部空格，
   ``mes_iqc_inspection.supplier_name`` 用的是 ``'宁波紧固件（模拟）'``。跨表比对一律先
   ``_norm()``（去全部空白）再比。
5. **IQC 只覆盖 1 家 1 类料。**  60 行全是 ``宁波紧固件``、料号全是 ``BOM-*-203``
   （锁体螺栓 M6）。**铰链螺栓 M8（``BOM-*-201``）没有来料检验记录**——不能说"来料
   全检合格"。
6. **``mes_supplier`` 有 3 家不在 BOM 里**（``SUP-T1-005`` / ``SUP-T3-002`` /
   ``SUP-T3-004``），它们没有任何料号，也没有点位暴露面。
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
T_ROUTE = "mes_process_route"
T_TIGHT = "mes_tightening_result"

EXPECT_SUPPLIERS = 14
EXPECT_PROFILE_ROWS = 42
EXPECT_IQC_ROWS = 60
EXPECT_BOM_ROWS = 56
EXPECT_LATEST_SNAPSHOT = "2026-11-09"

# 生成规则：低 ⟺ quality_score >= 85；中 = 其余随机档；高 = 人工硬置
LOW_RISK_MIN_SCORE = 85.0

# 风险级排序用（越前越危险）
RISK_ORDER = ("高", "中", "低")

# 跨期恶化的信号字段与跃升阈值。
# 阈值取在随机噪声的天花板之上：生成器里 spc_rel_count ∈ [0,2]、vin_count ∈ [0,3]、
# abnormal_freq ∈ [0,3]，所以 +5/+5/+4 的跃升不可能由噪声产生。
SIGNAL_FIELDS = ("abnormal_freq", "spc_rel_count", "vin_count")
SIGNAL_JUMPS = {"abnormal_freq": 4, "spc_rel_count": 5, "vin_count": 5}

# 料名关键字 → ``mes_process_route.part_name`` 的组前缀。
# 顺序有意义：先命中先返回。``锁体螺栓M6`` 同时含"锁体"，``铰链螺栓M8`` 同时含"铰链"，
# 两者互不包含，所以这里的顺序只为可读性。
ROUTE_ALIASES = (
    ("铰链", "铰链"),
    ("锁体", "锁体"),
    ("门锁", "锁体"),
    ("锁芯", "锁体"),
    ("升降器", "升降器"),
    ("升降电机", "升降器"),
    ("限位器", "限位器"),
    ("防撞梁", "防撞梁加强板"),
)

RE_SPACE = re.compile(r"\s+")
RE_NUM = re.compile(r"-?\d+(?:\.\d+)?")
RE_WINDOW = re.compile(r"(\d{4}-\d{2}-\d{2})\s*~\s*(\d{2}-\d{2})")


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
    """去掉全部空白，用于跨表**名字**比对。

    实测 ``mes_supplier.supplier_name`` 与 ``mes_iqc_inspection.supplier_name``
    **都没有内部空格**（``'宁波紧固件（模拟）'``）。早先在终端里看到的
    ``'（模 拟）'`` 是 CJK 双宽字形造成的显示假象，不是数据问题。
    这里保留 ``_norm`` 只是防御性归一化，不改变任何现有比对结果。

    注意：**不要**把它用到 ``inspect_item`` 上——``'抗拉强度 MPa'`` 里的空格是
    合法的一部分，抹掉后就和别处的写法对不上了。
    """
    return RE_SPACE.sub("", s or "")


def _num(s):
    """从 ``actual_val`` 这类 VARCHAR 里抠数；``'通'`` 这类非数值返回 None。"""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    m = RE_NUM.search(str(s))
    return float(m.group(0)) if m else None


def _sql_in(values):
    return ", ".join(["%s"] * len(values))


# ---------------------------------------------------------------------------
# 取数
# ---------------------------------------------------------------------------

def _suppliers():
    return jac_db.query(
        "SELECT supplier_code, supplier_name, level_code, supply_cat, location, "
        "certification, access_status, annual_score FROM mes_supplier ORDER BY supplier_code",
        limit=None)


def _profile_rows():
    return jac_db.query(
        f"SELECT supplier_code, supplier_name, level_code, abnormal_freq, spc_rel_count, "
        f"vin_count, unplanned_stop_min, rpn_avg, quality_score, risk_level, snapshot_date "
        f"FROM {T_PROF} ORDER BY snapshot_date, supplier_code", limit=None)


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
        f"usage_per_car FROM {T_BOM} ORDER BY material_no", limit=None)


def _route_points():
    return jac_db.query(
        f"SELECT point_id, station_code, part_name, criticality, tool_id "
        f"FROM {T_ROUTE} ORDER BY point_id", limit=None)


def _nok_by_point():
    rows = jac_db.query(
        f"SELECT point_id, COUNT(*) n FROM {T_TIGHT} WHERE status_code='NOK' "
        f"GROUP BY point_id", limit=None)
    return {r["point_id"]: int(r["n"]) for r in rows}


def _iqc(batch=None, supplier=None):
    sql = (f"SELECT inspect_no, material_no, batch_no, supplier_name, inspect_item, "
           f"standard_val, lower_limit, upper_limit, actual_val, judge_result, inspect_date "
           f"FROM {T_IQC}")
    where, params = [], []
    if batch:
        where.append("batch_no=%s")
        params.append(batch)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY batch_no, material_no, inspect_item"
    rows = jac_db.query(sql, params or None, limit=None)
    if supplier:
        want = _norm(supplier)
        rows = [r for r in rows if want in _norm(r["supplier_name"])]
    return rows


# ---------------------------------------------------------------------------
# 供应链暴露面：料号 → 工序组
# ---------------------------------------------------------------------------

def _material_route_group():
    """把每个 BOM 料号映射到 ``mes_process_route.part_name`` 的组名。

    做法不是硬编码对照表，而是**沿父级链向上找第一个能对上工序关键字的料名**：
    ``BOM-LF-302 冷镦线材`` → 父 ``BOM-LF-201 铰链螺栓M8`` → 命中"铰链"。
    找不到则返回 ``None``（例如内板冲压件、整门总成，它们没有独立拧紧点）。
    """
    rows = _bom()
    by_no = {r["material_no"]: r for r in rows}
    groups = {}
    for r in rows:
        node, seen, hit = r, set(), None
        while node is not None and node["material_no"] not in seen:
            seen.add(node["material_no"])
            name = node["material_name"] or ""
            for kw, grp in ROUTE_ALIASES:
                if kw in name:
                    hit = grp
                    break
            if hit:
                break
            node = by_no.get(node["parent_no"]) if node["parent_no"] else None
        groups[r["material_no"]] = hit
    return groups


def _points_by_group():
    pts = defaultdict(list)
    for p in _route_points():
        grp = (p["part_name"] or "").split("-")[0]
        pts[grp].append(p)
    return pts


def _exposure_data(supplier_code=None):
    groups = _material_route_group()
    pts = _points_by_group()
    nok = _nok_by_point()
    bom = _bom()
    sups = {s["supplier_code"]: s for s in _suppliers()}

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
                "materials": [],
                "route_groups": [],
                "points": [],
                "n_points": 0,
                "nok_rows_to_date": 0,
                "note": "该供应商在 mes_material_bom 中没有任何料号，无法计算工序暴露面",
            })
            continue
        grps = sorted({groups.get(m["material_no"]) for m in mats if groups.get(m["material_no"])})
        point_ids = []
        for g in grps:
            point_ids.extend(p["point_id"] for p in pts.get(g, []))
        point_ids = sorted(set(point_ids))
        crit = Counter(p["criticality"] for g in grps for p in pts.get(g, []))
        out.append({
            "supplier_code": code,
            "supplier_name": (sups.get(code) or {}).get("supplier_name"),
            "level_code": (sups.get(code) or {}).get("level_code"),
            "materials": [{
                "material_no": m["material_no"],
                "material_name": m["material_name"],
                "level_code": m["level_code"],
                "parent_no": m["parent_no"],
                "usage_per_car": _r(m["usage_per_car"], 2),
                "route_group": groups.get(m["material_no"]),
            } for m in mats],
            "route_groups": grps,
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

    groups = _material_route_group()
    bom = _bom()
    mat_by_sup = defaultdict(list)
    for m in bom:
        mat_by_sup[m["supplier_code"]].append(m["material_no"])
    iqc_by_sup = defaultdict(int)
    for r in _iqc():
        iqc_by_sup[_norm(r["supplier_name"])] += 1
    sup_names = {s["supplier_code"]: s["supplier_name"] for s in _suppliers()}

    cards = []
    for r in rows:
        code = r["supplier_code"]
        cards.append({
            "supplier_code": code,
            "supplier_name": r["supplier_name"],
            "level_code": r["level_code"],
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
            "n_iqc_rows": iqc_by_sup.get(_norm(sup_names.get(code, "")), 0),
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
                           "quality_score": c["quality_score"]}
                          for c in cards if c["risk_level"] == "高"],
            "no_bom_link": sorted(c["supplier_code"] for c in cards if c["n_bom_materials"] == 0),
            "no_iqc_cover": sorted(c["supplier_code"] for c in cards if c["n_iqc_rows"] == 0),
        },
        "cards": cards,
        "caveats": [
            "risk_level 的『高』是人工硬置项，不能由 quality_score 推出（见 SKILL.md 第一节）",
            "rpn_avg 是 1~5 分制均值，与 mes_fmea_failure_mode.rpn（S×O×D，140~280）不同量纲",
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
            # T1-003 的质量分在 11-02 反而升了 1.9，但 spc 0→8、vin 1→12、停机 6→22。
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
            "low_if_score_ge": LOW_RISK_MIN_SCORE,
            "observed": "quality_score >= 85 → 低；其余 → 中；『高』仅人工设定",
            "high_is_manual": True,
            "escalation": {"any_signal_jump": SIGNAL_JUMPS,
                           "or_risk_level_upgraded": True,
                           "note": "质量分下滑只作参考，不单独判为恶化"},
        },
        "caveats": [
            "跨期恶化只说明指标变了，不等于已经确认外部原因",
            "severity=signal 才是有运营指标支撑的恶化；level_only 只是质量分跨过 85 线造成的低→中，"
            "本数据 11-09 期的 4 家都属于随机漂移，不要与 11-02 的 SUP-T2-001 / SUP-T1-003 相提并论",
            "质量分不可靠：SUP-T1-003 在 11-02 期质量分 74.1→76.0（上升），但 SPC 关联数 0→8、"
            "受影响 VIN 1→12、非计划停机 6→22 分钟，实际已显著恶化",
            "T1 的恶化常由上游 T2 传导：本数据中 SUP-T1-003（门锁）与 SUP-T2-001（紧固件）同期恶化",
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

    by_item = defaultdict(lambda: {"n": 0, "bad": 0})
    by_batch = defaultdict(lambda: {"n": 0, "bad": 0, "date": None})
    fails = []
    for r in rows:
        item, batch = r["inspect_item"], r["batch_no"]
        by_item[item]["n"] += 1
        by_batch[batch]["n"] += 1
        by_batch[batch]["date"] = str(r["inspect_date"])
        if r["judge_result"] == "不合格":
            by_item[item]["bad"] += 1
            by_batch[batch]["bad"] += 1
            lo, hi, av = _num(r["lower_limit"]), _num(r["upper_limit"]), _num(r["actual_val"])
            dev = None
            if av is not None and hi is not None and av > hi:
                dev = {"side": "upper", "limit": _r(hi, 3), "actual": _r(av, 3),
                       "excess": _r(av - hi, 3), "excess_pct": _r((av - hi) / hi * 100, 2) if hi else None}
            elif av is not None and lo is not None and av < lo:
                dev = {"side": "lower", "limit": _r(lo, 3), "actual": _r(av, 3),
                       "shortfall": _r(lo - av, 3)}
            fails.append({
                "inspect_no": r["inspect_no"],
                "batch_no": batch,
                "material_no": r["material_no"],
                "supplier_name": r["supplier_name"],
                "inspect_item": item,
                "standard_val": r["standard_val"],
                "lower_limit": r["lower_limit"],
                "upper_limit": r["upper_limit"],
                "actual_val": r["actual_val"],
                "inspect_date": str(r["inspect_date"]),
                "deviation": dev,
            })

    total = len(rows)
    bad = len(fails)
    return {
        "n_rows": total,
        "n_bad": bad,
        "pass_rate_pct": _r((total - bad) / total * 100, 2),
        "scope": {
            "suppliers": sorted({r["supplier_name"] for r in rows}),
            "batches": sorted({r["batch_no"] for r in rows}),
            "materials": sorted({r["material_no"] for r in rows}),
            "items": sorted({r["inspect_item"] for r in rows}),
            "date_range": [str(min(r["inspect_date"] for r in rows)),
                           str(max(r["inspect_date"] for r in rows))],
        },
        "by_item": {k: {**v, "pass_rate_pct": _r((v["n"] - v["bad"]) / v["n"] * 100, 2)}
                    for k, v in sorted(by_item.items())},
        "by_batch": {k: {**v, "pass_rate_pct": _r((v["n"] - v["bad"]) / v["n"] * 100, 2)}
                     for k, v in sorted(by_batch.items())},
        "failures": fails,
        "caveats": [
            "来料检验只覆盖锁体螺栓 M6（料号 BOM-*-203）；铰链螺栓 M8（BOM-*-201）无 IQC 记录",
            "检验项里『螺纹通止规』的实测值是『通/不通』，不是数值，不参与超差量化",
            "mes_iqc_inspection.supplier_name 与 mes_supplier.supplier_name 可能有内部空格差异，比对前须去空白",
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
            "料号→工序的映射靠料名关键字与父级链推导，非源数据明示的对照表",
            "mes_process_route 的 part_name 有 5 组（铰链/锁体/升降器/限位器/防撞梁加强板），"
            "内板、密封条、整门总成没有独立拧紧点",
            "防撞梁加强板在工序表里有 4 个点，但 BOM 里没有任何料号指向它",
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
        "note": ("按期次对比时每格是 14 家；按层级对比时每格是这家层级在 3 期共 3n 行，"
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
        f"SELECT supplier_code, snapshot_date, COUNT(*) n FROM {T_PROF} "
        f"GROUP BY supplier_code, snapshot_date HAVING n > 1", limit=None)
    if dup:
        problems.append({"kind": "dup", "msg": f"{T_PROF} 存在重复 (supplier_code, snapshot_date)",
                         "rows": dup})
    facts["n_periods"] = len({str(r["snapshot_date"]) for r in _profile_rows()})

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

    # 断言 SQ-01：SUP-T2-001 最新一期 质量分 68.0 / 风险 高
    t2 = next((r for r in latest if r["supplier_code"] == "SUP-T2-001"), None)
    facts["SQ-01"] = {"quality_score": _r(t2["quality_score"], 1) if t2 else None,
                      "risk_level": t2["risk_level"] if t2 else None}
    if not t2:
        problems.append({"kind": "missing", "msg": "缺少 SUP-T2-001"})
    elif abs(float(t2["quality_score"]) - 68.0) > 0.05 or t2["risk_level"] != "高":
        problems.append({"kind": "assert", "id": "SQ-01",
                         "msg": f"SUP-T2-001 期望 68.0/高，实际 {t2['quality_score']}/{t2['risk_level']}"})

    # 断言 SQ-02：11-02 期 T2-001 与上游 T1-003 同步"运营指标跃升"
    # 注意判据不是质量分：T1-003 的质量分在这一期是**上升**的（74.1 → 76.0）。
    esc = {e["supplier_code"]: e for e in
           _risk_data(argparse.Namespace(min_drop=5.0))["escalations"]}
    facts["SQ-02"] = {c: {"period": esc[c]["to_snapshot"],
                          "score": [esc[c]["score_from"], esc[c]["score_to"]],
                          "jumps": esc[c]["signal_jumps"]}
                      for c in ("SUP-T2-001", "SUP-T1-003") if c in esc}
    for c in ("SUP-T2-001", "SUP-T1-003"):
        if c not in esc:
            problems.append({"kind": "assert", "id": "SQ-02",
                             "msg": f"{c} 在 11-02 期未识别到指标跃升"})
        elif esc[c]["to_snapshot"] != "2026-11-02":
            problems.append({"kind": "assert", "id": "SQ-02",
                             "msg": f"{c} 恶化期次期望 2026-11-02，实际 {esc[c]['to_snapshot']}"})
        elif not esc[c]["signal_jumps"]:
            problems.append({"kind": "assert", "id": "SQ-02",
                             "msg": f"{c} 被判恶化但没有任何信号字段跃升"})

    # 断言 SQ-03：LOT-2610-B 摩擦系数 4 行不合格、实测 0.161 超上限 0.14
    iqc_b = _iqc_data(argparse.Namespace(batch="LOT-2610-B", supplier=None))
    fric = [f for f in iqc_b["failures"] if f["inspect_item"] == "摩擦系数"]
    facts["SQ-03"] = {"n_bad": iqc_b["n_bad"], "n_friction_bad": len(fric),
                      "actual": fric[0]["actual_val"] if fric else None,
                      "deviation": fric[0]["deviation"] if fric else None}
    if iqc_b["n_bad"] != 4 or len(fric) != 4:
        problems.append({"kind": "assert", "id": "SQ-03",
                         "msg": f"LOT-2610-B 期望 4 行不合格且全为摩擦系数，实际 {iqc_b['n_bad']}/{len(fric)}"})
    elif fric[0]["deviation"] is None or fric[0]["deviation"]["side"] != "upper":
        problems.append({"kind": "assert", "id": "SQ-03",
                         "msg": "摩擦系数超差未识别为超上限"})

    # 断言 SQ-04：IQC 只覆盖 1 家、4 个料号、5 个批次
    iqc_all = _iqc_data(argparse.Namespace(batch=None, supplier=None))
    facts["SQ-04"] = {"n_suppliers": len(iqc_all["scope"]["suppliers"]),
                      "n_materials": len(iqc_all["scope"]["materials"]),
                      "n_batches": len(iqc_all["scope"]["batches"])}
    if facts["SQ-04"]["n_suppliers"] != 1:
        warnings.append({"kind": "coverage",
                         "msg": f"IQC 覆盖供应商数由 1 变为 {facts['SQ-04']['n_suppliers']}，请复核 SKILL.md 的覆盖声明"})
    if facts["SQ-04"]["n_batches"] != 5:
        problems.append({"kind": "assert", "id": "SQ-04",
                         "msg": f"IQC 批次数期望 5，实际 {facts['SQ-04']['n_batches']}"})

    # 断言 SQ-05：3 家供应商无 BOM 料号
    bom_sups = {r["supplier_code"] for r in _bom()}
    orphan = sorted({s["supplier_code"] for s in _suppliers()} - bom_sups)
    facts["SQ-05"] = orphan
    if len(orphan) != 3:
        problems.append({"kind": "assert", "id": "SQ-05",
                         "msg": f"无 BOM 料号的供应商期望 3 家，实际 {len(orphan)}：{orphan}"})

    # 断言 SQ-06：低 ⟺ quality_score >= 85；高 只出现在 qs=68
    bad_low = jac_db.query(
        f"SELECT supplier_code, quality_score, risk_level FROM {T_PROF} "
        f"WHERE risk_level='低' AND quality_score < %s", [LOW_RISK_MIN_SCORE], limit=None)
    bad_high = jac_db.query(
        f"SELECT supplier_code, quality_score FROM {T_PROF} "
        f"WHERE risk_level='高' AND ABS(quality_score - 68.0) > 0.05", limit=None)
    facts["SQ-06"] = {"low_below_85": len(bad_low), "high_not_68": len(bad_high)}
    if bad_low:
        problems.append({"kind": "assert", "id": "SQ-06",
                         "msg": "存在 risk_level='低' 但 quality_score<85 的行", "rows": bad_low})
    if bad_high:
        warnings.append({"kind": "rule",
                         "msg": "risk_level='高' 不再全部来自 qs=68 的人工硬置项，规则说明需复核",
                         "rows": bad_high})

    # 断言 SQ-07：供应商名是干净的（无内部空格）；IQC 的 inspect_item 里
    # '抗拉强度 MPa' 的空格是合法的，不得对其去空格归一化
    raw = [s["supplier_name"] for s in _suppliers()]
    spaced = [n for n in raw if RE_SPACE.search(n)]
    items = sorted({r["inspect_item"] for r in _iqc()})
    facts["SQ-07"] = {
        "n_supplier_names_with_space": len(spaced),
        "iqc_items": items,
        "items_broken_by_norm": [i for i in items if _norm(i) != i],
    }
    if spaced:
        problems.append({"kind": "assert", "id": "SQ-07",
                         "msg": "供应商名出现内部空格，跨表 join 会失配", "rows": spaced})
    if not facts["SQ-07"]["items_broken_by_norm"]:
        warnings.append({"kind": "assumption",
                         "msg": "IQC 检验项里已无含合法空格的取值，_norm 可安全用于 inspect_item"})

    # 断言 SQ-08：暴露面拓扑 —— 铰链 24 点 / 锁体 12 点 / 合计 56
    pts = _points_by_group()
    facts["SQ-08"] = {k: len(v) for k, v in sorted(pts.items())}
    if facts["SQ-08"].get("铰链") != 24 or facts["SQ-08"].get("锁体") != 12:
        problems.append({"kind": "assert", "id": "SQ-08",
                         "msg": f"工序点位分布变化：{facts['SQ-08']}"})
    if sum(len(v) for v in pts.values()) != EXPECT_BOM_ROWS:
        warnings.append({"kind": "coverage",
                         "msg": "工序点位数与 BOM 行数不再相等"})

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
    parser = jac_cli.build_parser("江淮 POC 供应商质量画像与来料检验核验", with_common=False)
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
                       help="来料检验合格率与超差复核")
    p.add_argument("--batch", help="只看某个批次，如 LOT-2610-B")
    p.add_argument("--supplier", help="按供应商名过滤（内部空格自动忽略）")
    p.set_defaults(func=_iqc_cmd)

    p = sub.add_parser("exposure", parents=[jac_cli.common_parent()],
                       help="供应商→料号→工序→点位暴露面")
    p.add_argument("--supplier", help="供应商编码，如 SUP-T2-001；不给则列出全部有料号的")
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
    raise SystemExit(main())
