#!/usr/bin/env python3
"""jac-rca —— 江淮尊界 S800 拧紧质量问题四维根因分析。

给定一个已经确认的异常（点号/时间窗/错误码/缺陷码），回答两件事：

    1. 哪个维度最像原因（参数层 / 硬件层 / 运维层 / 工况层，与 FMEA dim_category 同词表）
    2. 这个结论有多可信（六因子加权 → A/B/C/D）

证据只取可复算的四类：IQC 来料检验、设备健康快照、段内集中度（同点基线 + 二项 z）、
FMEA 机理词条。**不读 mes_trace_link.conclusion** —— 那是人工写好的标注答案，
读它等于抄答案；`check` 子命令证明在不用它的情况下五条真值仍能命中。

用法见 SKILL.md。
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from statistics import median

_HERE = Path(__file__).resolve()
_SHARED = _HERE.parents[2] / "_shared"
if str(_SHARED) not in sys.path:
    sys.path.insert(0, str(_SHARED))

import jac_cli  # noqa: E402
import jac_db  # noqa: E402
import jac_dict  # noqa: E402
import jac_specs  # noqa: E402
import jac_stats  # noqa: E402

TABLE = "mes_tightening_result"
TS_FMT = "%Y-%m-%d %H:%M:%S"

# ── 维度词表：与 mes_fmea_failure_mode.dim_category 完全一致 ──────────────────
DIMS = ("参数层", "硬件层", "运维层", "工况层")
DIM_TIP = {
    "参数层": "来料/批次特性、工艺参数、工具标定、程序目标值",
    "硬件层": "工具与设备本体磨损、轴承/套筒劣化、健康分下滑",
    "运维层": "操作员动作、漏工序、混批清线、班次交接",
    "工况层": "环境温湿度、尺寸链与装配间隙等边界条件",
}

# ── 六因子权重（和 = 1.20，缺失因子按可用权重归一化）─────────────────────────
WEIGHTS = {
    "evidence_sufficiency": 0.30,
    "mechanism_fit": 0.25,
    "historical_frequency": 0.20,
    "temporal_alignment": 0.15,
    "exclusivity": 0.10,
    "data_coverage": 0.20,
}
WEIGHT_SUM = round(sum(WEIGHTS.values()), 2)          # 1.20
FACTOR_TIP = {
    "evidence_sufficiency": "样本量 × 旁证条数",
    "mechanism_fit": "FMEA 机理词条是否对得上（部位 + 维度 + 失效原因）",
    "historical_frequency": "FMEA 历史频次 + 该实体历史上还出过多少次同类问题",
    "temporal_alignment": "证据时间点与异常窗口的先后是否说得通",
    "exclusivity": "比其他候选强多少（唯一候选记 0.5）",
    "data_coverage": "该维度可查数据源覆盖比例",
}

GRADE_A, GRADE_B, GRADE_C = 0.80, 0.50, 0.30
GRADE_LABEL = {"A": "证据完备", "B": "证据较强", "C": "有一定证据", "D": "证据不足"}

# 旁证 / 样本量分档
N_BUCKETS = ((200, 1.0), (100, 1.0), (50, 0.90), (20, 0.75), (10, 0.55), (5, 0.35))
CORR_BUCKETS = {0: 0.0, 1: 0.70, 2: 0.85}             # >=3 → 1.0
LAG_BUCKETS = ((3, 1.0), (7, 0.85), (14, 0.65))       # >14 天 → 0.40

# 集中度判定（与 jac-anomaly-detection 同一口径）
MIN_SHARE = 0.5
MIN_LIFT = 3.0
Z_BINOM_STRONG = 4.0
MIN_BASE_N = 20
# 批次按班次轮换：常见批次出现在事件里是常态，只有稀有批次才有区分度
LOT_INFORMATIVE_MAX_BASE = 0.10

# 等级封顶
CAP_SUPPORT_N = 20          # 支撑记录 <20 → 封顶 B
CAP_COVERAGE = 0.5          # 覆盖 <50% → 封顶 C
CAP_MECHANISM = 0.0         # FMEA 无词条 → 封顶 C

MIN_SAMPLES = 30            # 基线样本不足则不判集中度
MIN_SYMPTOM_FOR_CONC = 5    # 症状记录少于 5 条，集中度不判（GT-02 只有 8 条）
MAX_CANDIDATES = 12

# 反证（against）信号对证据充分度的扣减：1 条 ×0.7，2 条 ×0.4，再多不继续压
AGAINST_UNIT = 0.30
AGAINST_FLOOR = 0.40
# 窗口外 NOK 率至少要是全表的 1.5 倍，才把“历史频次”当支持证据
HISTORY_SUPPORT_REL = 1.5

CAVEATS = [
    "本技能只做四维归因排序，不做责任认定；等级 A 也只代表'证据齐全'，不代表已验证。",
    "ties_tighten_seq 全表恒为 1，无法验证'未按对角顺序拧紧'这类动作类原因，"
    "此类结论只能给到 C 级并注明'需现场复拧验证'。",
    "FMEA 的 equipment_id 与实际 tool_id 可能不一致（FM-005 记 TQ-018，升降器实际用 TQ-022），"
    "机理匹配按部位语义做，equipment_id 一致只作为加分项。",
    "mes_trace_link.conclusion 是人工标注答案，本技能一律不读。",
]

BOUNDARY = (
    "以上是按可复算证据排出的嫌疑顺序，不是责任认定。"
    "A/B 级可作为排查首选，C 级只能当作'值得看一眼'的线索，D 级请当作已排除。"
)


# ══════════════════════════════════════════════════════════════════════════
# 基础工具
# ══════════════════════════════════════════════════════════════════════════
def _anchor() -> datetime:
    """数据末端时间；不用 now()，否则空窗。"""
    raw = jac_db.scalar(f"SELECT MAX(ts) FROM {TABLE}")
    if isinstance(raw, datetime):
        return raw
    return datetime(2026, 11, 12, 23, 59, 59)


def _to_dt(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    text = str(value).strip().replace("T", " ")
    for fmt in (TS_FMT, "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[: len(fmt) + 2].strip(), fmt)
        except ValueError:
            continue
    return None


def _parse_day(text):
    d = _to_dt(text)
    if d is None:
        raise ValueError(f"无法解析日期：{text!r}（要 YYYY-MM-DD）")
    return d.strftime("%Y-%m-%d")


# 窗口参数只接受纯时间串：MySQL 对 "2026-11-07 17:00:00 --error-code X" 会
# 静默截断成合法时间并只发一条 warning，异常会悄悄算到别的窗口上。
TS_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?$")


def _chk_ts(value, flag):
    if value is None:
        return None
    text = str(value).strip()
    if not TS_PATTERN.match(text):
        raise ValueError(f"{flag} 不是合法时间：{text!r}（要 YYYY-MM-DD[ HH:MM[:SS]]）")
    return text


def _f(value, nd=4):
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    try:
        return round(float(value), nd)
    except (TypeError, ValueError):
        return value


def _pct(num, den):
    if not den:
        return None
    return round(num / den, 4)


def _resolve_window(args):
    """→ (start, end, label)。无窗口信息时返回 (None, None, "all")。"""
    start = _chk_ts(getattr(args, "start", None), "--start")
    end = _chk_ts(getattr(args, "end", None), "--end")
    day = getattr(args, "date", None)
    if day:
        d = _parse_day(day)
        start = start or f"{d} 00:00:00"
        end = end or f"{d} 23:59:59"
    days = int(getattr(args, "days", 0) or 0)
    if not start and days > 0:
        start = (_anchor() - timedelta(days=days)).strftime(TS_FMT)
    if not start:
        return None, None, "all"
    end = end or "2099-01-01 00:00:00"
    if end < start:
        raise ValueError(f"窗口终点早于起点：{start} > {end}")
    return start, end, f"{start} ~ {end}"


def _point_meta(point_id):
    try:
        p = jac_dict.point(point_id) or {}
    except Exception:                                    # noqa: BLE001
        p = {}
    return {
        "point_id": point_id,
        "part_name": p.get("part_name") or "",
        "tool_id": p.get("tool_id") or "",
        "station_code": p.get("station_code") or "",
        "criticality": p.get("criticality") or "",
    }


def _line_of(point_id):
    """点时序属于哪条线（环境数据只按线存）。"""
    prefix = (point_id or "")[:2].upper()
    return "总装-车门线" if prefix in {"LH", "LR", "RH", "RR", "LF", "RF"} else None


# ══════════════════════════════════════════════════════════════════════════
# 症状记录
# ══════════════════════════════════════════════════════════════════════════
SELECT_COLS = (
    "id, record_id, vin, point_id, part_name, tool_id, ts, target_torque, "
    "peak_torque, final_torque, final_angle, status_code, error_code, "
    "operator_id, shift, bolt_lot"
)


def _fetch(args):
    where, params = [], []
    pid = getattr(args, "point_id", None)
    if pid:
        where.append("point_id = %s")
        params.append(pid)
    code = getattr(args, "error_code", None)
    if code:
        where.append("error_code = %s")
        params.append(code)
    start, end, _ = _resolve_window(args)
    if start:
        where.append("ts >= %s")
        params.append(start)
    if end:
        where.append("ts <= %s")
        params.append(end)
    sql = f"SELECT {SELECT_COLS} FROM {TABLE}"
    if where:
        sql += " WHERE " + " AND ".join(where)
    return jac_db.query(sql + " ORDER BY ts", params, limit=None)


def _symptom(args, rows):
    """从窗口记录里挑出症状行。返回 (symptom_rows, basis)。"""
    if not rows:
        return [], "empty_window"
    code = getattr(args, "error_code", None)
    if code:
        return rows, f"error_code={code}"
    nok = [r for r in rows if (r.get("status_code") or "").upper() == "NOK"]
    if nok:
        return nok, "status_code=NOK"
    return rows, "all_records_in_window"


def _metric_of(args) -> str:
    m = (getattr(args, "metric", None) or "torque").lower()
    return {"torque": "final_torque", "peak": "peak_torque", "angle": "final_angle"}.get(m, "final_torque")


# ══════════════════════════════════════════════════════════════════════════
# 集中度（同点基线 + 二项 z）
# ══════════════════════════════════════════════════════════════════════════
_DIM_INDEX_CACHE: dict[tuple, dict] = {}


def _dim_index(points, dim):
    """{point_id: Counter(维度取值)}；分母只用这些点自己的历史。"""
    key = (tuple(sorted(points)), dim)
    if key in _DIM_INDEX_CACHE:
        return _DIM_INDEX_CACHE[key]
    col = {"bolt_lot": "bolt_lot", "tool_id": "tool_id",
           "operator_id": "operator_id", "shift": "shift"}[dim]
    out: dict[str, Counter] = {}
    if points:
        marks = ",".join(["%s"] * len(points))
        sql = (f"SELECT point_id, {col} AS v, COUNT(*) AS c FROM {TABLE} "
               f"WHERE point_id IN ({marks}) AND {col} IS NOT NULL GROUP BY point_id, {col}")
        for row in jac_db.query(sql, list(points), limit=None):
            out.setdefault(row["point_id"], Counter())[row["v"]] = int(row["c"])
    _DIM_INDEX_CACHE[key] = out
    return out


_GLOBAL_CACHE: dict[str, Counter] = {}


def _global_dist(dim):
    """全表在某维度上的分布（4~10 个取值，一次 GROUP BY 足够）。"""
    if dim in _GLOBAL_CACHE:
        return _GLOBAL_CACHE[dim]
    col = {"bolt_lot": "bolt_lot", "tool_id": "tool_id",
           "operator_id": "operator_id", "shift": "shift"}[dim]
    sql = (f"SELECT {col} AS v, COUNT(*) AS c FROM {TABLE} "
           f"WHERE {col} IS NOT NULL GROUP BY {col}")
    c = Counter({r["v"]: int(r["c"]) for r in jac_db.query(sql, limit=None)})
    _GLOBAL_CACHE[dim] = c
    return c


_GLOBAL_RATE: list = []


def _global_nok_rate():
    """全表 NOK 率（所有 error_code 合计），作为历史频次的分母基准。"""
    if _GLOBAL_RATE:
        return _GLOBAL_RATE[0]
    row = jac_db.query_one(
        f"SELECT SUM(status_code = 'NOK') AS nok, COUNT(*) AS n FROM {TABLE}") or {}
    n = int(row.get("n") or 0)
    rate = (int(row.get("nok") or 0) / n) if n else 0.0
    _GLOBAL_RATE.append(rate)
    return rate


def _concentration(rows, dim, points, value=None):
    """症状记录在某个维度上的过度代表程度。

    基线用**全表分布**：症状集是给定的，问题是"哪个实体在坏样本里过多了"。
    同点基线（只算受影响的那几个点）会反过来害人——工具固定绑点时该工具的
    同点占比本来就是 100%，lift 恒等于 1，真正的差异被抹平。同点值仍然报出来，
    供人判断"是不是这个点天生就差"。
    """
    col = {"bolt_lot": "bolt_lot", "tool_id": "tool_id",
           "operator_id": "operator_id", "shift": "shift"}[dim]
    counts = Counter(r.get(col) for r in rows if r.get(col))
    if not counts:
        return None
    gbase = _global_dist(dim)
    gtotal = sum(gbase.values())
    same = Counter()
    for p in points:
        same.update(_dim_index(points, dim).get(p, Counter()))
    same_total = sum(same.values())
    value, n = (counts.most_common(1)[0] if value is None
                else (value, counts.get(value, 0)))
    if not n:
        return None
    total = sum(counts.values())
    share = n / total
    base_share = (gbase.get(value, 0) / gtotal) if gtotal else None
    same_share = (same.get(value, 0) / same_total) if same_total else None
    lift = round(share / base_share, 2) if base_share else None
    z = None
    if base_share and 0 < base_share < 1:
        sd = (total * base_share * (1 - base_share)) ** 0.5
        z = round((n - total * base_share) / sd, 2) if sd else None
    ok = bool(
        share >= MIN_SHARE and lift is not None and lift > MIN_LIFT
        and z is not None and z >= Z_BINOM_STRONG
        and gtotal >= MIN_BASE_N and total >= MIN_SYMPTOM_FOR_CONC
    )
    if ok and dim == "bolt_lot" and base_share and base_share > LOT_INFORMATIVE_MAX_BASE:
        ok = False                                     # 常见批次轮换，无区分度
    return {
        "value": value, "n": n, "total": total, "share": round(share, 3),
        "base_share": round(base_share, 4) if base_share is not None else None,
        "base_scope": "全表",
        "same_point_base_share": round(same_share, 4) if same_share is not None else None,
        "lift": lift, "z_binom": z, "qualifies": ok,
        "top3": [[k, v] for k, v in counts.most_common(3)],
    }


# ══════════════════════════════════════════════════════════════════════════
# 证据源
# ══════════════════════════════════════════════════════════════════════════
_FMEA_CACHE = None


def _fmea_all():
    global _FMEA_CACHE
    if _FMEA_CACHE is None:
        _FMEA_CACHE = jac_db.query(
            "SELECT fm_id, process_name, equipment_id, failure_mode, failure_cause, "
            "dim_category, effect, severity_s, occurrence_o, detection_d, rpn, "
            "detect_method, control_measure, history_freq FROM mes_fmea_failure_mode",
            limit=None,
        )
    return _FMEA_CACHE


def _part_family(part_name):
    """部位关键词，用于与 FMEA.failure_mode 对齐（不依赖 equipment_id）。"""
    name = part_name or ""
    for key in ("锁体", "铰链", "升降器", "防撞梁", "限位器", "门锁", "密封条", "车窗"):
        if key in name:
            return key
    return name[:4]


def _fmea_for(part_name, dim=None):
    fam = _part_family(part_name)
    hits = [f for f in _fmea_all() if fam and fam in (f.get("failure_mode") or "")]
    if dim:
        hits = [f for f in hits if f.get("dim_category") == dim] or hits
    return hits


# 每个维度"机理关键词"，用于判断候选的证据是否落在对应失效原因上
DIM_KEYWORDS = {
    "参数层": ("摩擦系数", "标定", "目标值", "程序", "预紧力", "批次", "来料", "膜厚"),
    "硬件层": ("磨损", "轴承", "套筒", "内六角", "劣化", "发热", "电极"),
    "运维层": ("操作员", "对角", "漏工序", "清线", "混批", "交接", "拆检"),
    "工况层": ("间隙", "尺寸链", "环境", "温湿度", "洁净度", "板件"),
}

# 候选类型的"默认维度"：只作先验。真正的维度由命中的 FMEA 机理反推——
# 同一个工具既可能是硬件层（套筒磨损），也可能是参数层（标定漂移），
# 而 poc_ground_truth.truth_dim 就是按 FMEA.dim_category 标注的。
KIND_DIM_HINT = {
    "batch": "参数层", "tool": "硬件层", "operator": "运维层",
    "shift": "运维层", "env": "工况层",
}

# 症状错误码 → FMEA.failure_mode 的语义关键词（对齐失效模式，而不是只对齐维度）
ERROR_SYMPTOM = {
    "E-SLIP": ("滑",),
    "E-LOW": ("不足", "偏低"),
    "E-HIGH": ("偏高",),
    "E-ANGLE": ("角度",),
}

# FMEA.failure_cause 到底在指向“哪一类实体”。mechanism_fit 必须比这个，而不是
# 只比维度：FM-001 的 equipment_id 记 TQ-014，但它的失效原因是“螺栓摩擦系数偏高”
# ——那是来料（batch）的错，不是工具本体的错。旧版只因为 equipment_id 相等就
# 给工具 1.0，等于把材料问题算到工具头上。
CAUSE_TARGET = (
    (("摩擦系数", "来料", "膜厚", "热处理"), "batch"),
    (("标定", "目标值", "程序", "漂移"), "tool"),
    (("磨损", "套筒", "轴承", "内六角", "电极", "发热"), "tool"),
    (("操作员", "对角", "漏工序", "清线", "混批", "交接"), "operator"),
    (("间隙", "尺寸链", "环境", "洁净度", "温湿度", "湿度"), "env"),
)


def _cause_targets(cause):
    return {kind for kws, kind in CAUSE_TARGET if any(k in (cause or "") for k in kws)}


def _iqc_for_lot(lot):
    """来料检验记录。判据用 judge_result 去空格比较——实测只有 `合格`/`不合格` 两种，
    去空格是防御式的（上游若补录带空格变体也不至于漏判），不要当成数据事实。"""
    if not lot:
        return []
    rows = jac_db.query(
        "SELECT inspect_no, material_no, batch_no, supplier_name, inspect_item, "
        "standard_val, lower_limit, upper_limit, actual_val, judge_result, inspect_date "
        "FROM mes_iqc_inspection WHERE batch_no = %s ORDER BY inspect_no",
        [lot], limit=None,
    )
    for r in rows:
        r["judged_ok"] = (r.get("judge_result") or "").replace(" ", "") == "合格"
        try:
            r["actual_num"] = float(r.get("actual_val"))
        except (TypeError, ValueError):
            r["actual_num"] = None
        try:
            r["lower_num"] = float(r.get("lower_limit"))
        except (TypeError, ValueError):
            r["lower_num"] = None
        try:
            r["upper_num"] = float(r.get("upper_limit"))
        except (TypeError, ValueError):
            r["upper_num"] = None
    return rows


def _iqc_verdict(rows):
    """→ {n, n_fail, fails:[...], items:[...], latest_date, friction}"""
    fails = [r for r in rows if not r["judged_ok"]]
    friction = [r for r in rows if (r.get("inspect_item") or "") == "摩擦系数"]
    dates = [_to_dt(r.get("inspect_date")) for r in rows]
    dates = [d for d in dates if d]
    return {
        "n": len(rows),
        "n_fail": len(fails),
        "fails": [
            {
                "inspect_no": r["inspect_no"], "item": r["inspect_item"],
                "actual": r["actual_num"], "lower": r["lower_num"], "upper": r["upper_num"],
                "judge": (r.get("judge_result") or "").replace(" ", ""),
            }
            for r in fails
        ],
        "items": sorted({r["inspect_item"] for r in rows if r.get("inspect_item")}),
        "latest_date": max(dates).strftime(TS_FMT) if dates else None,
        "friction": [r["actual_num"] for r in friction if r["actual_num"] is not None],
    }


def _supplier_of_lot(lot):
    if not lot:
        return None
    rows = jac_db.query(
        "SELECT DISTINCT supplier_name FROM mes_iqc_inspection WHERE batch_no = %s AND supplier_name IS NOT NULL",
        [lot], limit=None,
    )
    if not rows:
        return None
    name = (rows[0]["supplier_name"] or "").replace(" ", "")
    # 注意：不要用 SQL REPLACE()——jac_db 的只读守卫会把 REPLACE 当写关键字拒掉。
    # 供应商名在库里存在 '安徽华 翔' 这类空格污染，取出后在 Python 侧去掉空格再比。
    prof = [
        r for r in jac_db.query(
            "SELECT supplier_code, supplier_name, level_code, risk_level, quality_score, "
            "abnormal_freq, spc_rel_count, vin_count, rpn_avg, snapshot_date "
            "FROM mes_supplier_profile ORDER BY snapshot_date DESC", limit=None,
        )
        if (r.get("supplier_name") or "").replace(" ", "") == name
    ]
    if not prof:
        return {"name": name, "supplier_code": None, "risk_level": None}
    first = prof[0]
    return {
        "name": first["supplier_name"].replace(" ", ""),
        "supplier_code": first["supplier_code"],
        "level_code": first["level_code"],
        "risk_level": first.get("risk_level"),
        "quality_score": _f(first.get("quality_score"), 2),
        "abnormal_freq": first.get("abnormal_freq"),
        "spc_rel_count": first.get("spc_rel_count"),
        "vin_count": first.get("vin_count"),
        "rpn_avg": _f(first.get("rpn_avg"), 2),
        "snapshot_date": str(first.get("snapshot_date")),
        "n_snapshots": len(prof),
        "risk_history": [[str(r.get("snapshot_date")), r.get("risk_level")] for r in prof[:6]],
    }


def _health_for(equipment_id, until=None):
    """设备健康轨迹：first/last/slope/r2/current vs threshold。

    `until` 是"不许看未来"的截断点：事后才知道的劣化（比如 11-05 才换套筒）
    不能拿来解释 11-03 的异常，否则就是前视偏差。
    """
    if not equipment_id:
        return None
    sql = ("SELECT health_score, degrade_metric, current_value, threshold_value, "
           "failure_window, maintain_window, root_cause_cat, confidence, snapshot_date "
           f"FROM mes_equipment_health WHERE equipment_id = %s")
    params = [equipment_id]
    if until:
        sql += " AND snapshot_date <= %s"
        params.append(str(until)[:10])
    rows = jac_db.query(sql + " ORDER BY snapshot_date", params, limit=None)
    if not rows:
        return None
    if until:
        rows = [r for r in rows if str(r.get("snapshot_date"))[:10] <= str(until)[:10]]
        if not rows:
            return None
    scores = [float(r["health_score"]) for r in rows]
    t0, t1 = _to_dt(rows[0]["snapshot_date"]), _to_dt(rows[-1]["snapshot_date"])
    slope = r2 = None
    if t0 and t1 and len(rows) >= 3:
        xs = [( _to_dt(r["snapshot_date"]) - t0).days for r in rows]
        fit = jac_stats.linear_fit(xs, scores)
        slope, r2 = _f(fit.get("slope"), 4), _f(fit.get("r2"), 3)
    cur, thr = _f(rows[-1].get("current_value"), 3), _f(rows[-1].get("threshold_value"), 3)
    breached = None
    if cur is not None and thr is not None:
        breached = cur > thr if (rows[-1].get("degrade_metric") or "").find("温") >= 0 else None
    return {
        "equipment_id": equipment_id,
        "n_snapshots": len(rows),
        "first_date": str(rows[0].get("snapshot_date")),
        "last_date": str(rows[-1].get("snapshot_date")),
        "health_first": _f(scores[0], 2),
        "health_last": _f(scores[-1], 2),
        "health_min": _f(min(scores), 2),
        "drop": _f(scores[0] - scores[-1], 2),
        "slope_per_day": slope,
        "r2": r2,
        "degrade_metric": rows[-1].get("degrade_metric"),
        "current_value": cur,
        "threshold_value": thr,
        "breached": breached,
        "failure_window": rows[-1].get("failure_window"),
        "maintain_window": rows[-1].get("maintain_window"),
        "root_cause_cat": rows[-1].get("root_cause_cat"),
        "confidence": _f(rows[-1].get("confidence"), 2),
    }


def _env_series(point_id, start, end):
    """环境时序（只有总装-车门线有数据）。返回 P-TMT / P-HMT 的窗口均值与相关性。"""
    line = _line_of(point_id)
    if not line:
        return None
    try:
        import jac_ts
    except Exception:                                   # noqa: BLE001
        return {"available": False, "reason": "未安装 influxdb-client"}
    try:
        s_dt, e_dt = _to_dt(start), _to_dt(end)
        rng = "-90d"
        if s_dt:
            rng = f"{s_dt.strftime('%Y-%m-%dT%H:%M:%SZ')}"
        flux = (
            'from(bucket:"poc_ts") |> range(start:%s) '
            '|> filter(fn:(r)=>r._measurement=="mes_env_metric" and r.line=="%s" '
            'and r._field=="value") '
            '|> keep(columns:["_time","_value","param_code"]) |> pivot(rowKey:["_time"], '
            'columnKey:["param_code"], valueColumn:"_value")'
        ) % (rng, line)
        rows = jac_ts.query(flux)
    except Exception as exc:                            # noqa: BLE001
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
    if not rows:
        return {"available": False, "reason": "窗口内无环境数据"}
    out = {"available": True, "line": line, "n": len(rows), "params": {}}
    for code in ("P-TMT", "P-HMT"):
        vals = [r.get(code) for r in rows if isinstance(r.get(code), (int, float))]
        if vals:
            out["params"][code] = {
                "n": len(vals), "mean": _f(sum(vals) / len(vals), 2),
                "min": _f(min(vals), 2), "max": _f(max(vals), 2),
            }
    return out if out["params"] else {"available": False, "reason": "无 P-TMT/P-HMT 数值"}


# ══════════════════════════════════════════════════════════════════════════
# 打分
# ══════════════════════════════════════════════════════════════════════════
def _n_score(n):
    for floor, score in N_BUCKETS:
        if n >= floor:
            return score
    return 0.0


def _corr_score(k):
    return CORR_BUCKETS.get(k, 1.0)


def _lag_factor(lag_days):
    if lag_days is None:
        return 0.6
    lag = abs(lag_days)
    for limit, score in LAG_BUCKETS:
        if lag <= limit:
            return score
    return 0.40


def _grade(score):
    if score >= GRADE_A:
        return "A"
    if score >= GRADE_B:
        return "B"
    if score >= GRADE_C:
        return "C"
    return "D"


def _cap_grade(grade, cap):
    order = "ABCD"
    if order.index(grade) < order.index(cap):
        return cap
    return grade


def _combine(cand, runner_up_strength):
    """六因子加权 → 分数 / 等级 / 封顶说明。"""
    factors = {
        "evidence_sufficiency": cand["_evidence"],
        "mechanism_fit": cand["_mechanism"],
        "historical_frequency": cand["_history"],
        "temporal_alignment": cand["_temporal"],
        "exclusivity": None,
        "data_coverage": cand["_coverage"],
    }
    own = cand["_strength"]
    if runner_up_strength is None:
        factors["exclusivity"] = 0.5                     # 唯一候选
    elif own <= 0:
        factors["exclusivity"] = 0.0
    else:
        factors["exclusivity"] = max(0.0, min(1.0, 1.0 - runner_up_strength / own))

    used = sum(WEIGHTS[k] for k, v in factors.items() if v is not None)
    dropped = [k for k, v in factors.items() if v is None]
    if used <= 0:
        return {"score": 0.0, "grade": "D", "factors": factors, "dropped": dropped}
    score = sum(WEIGHTS[k] * v for k, v in factors.items() if v is not None) / used
    grade = _grade(score)
    caps = []
    for cap, why in cand.get("_force_caps") or []:
        caps.append((cap, why))
    if cand["support_n"] < CAP_SUPPORT_N:
        caps.append(("B", f"支撑记录仅 {cand['support_n']} 条（<{CAP_SUPPORT_N}），不足以给 A"))
    if cand["_coverage"] is not None and cand["_coverage"] < CAP_COVERAGE:
        caps.append(("C", f"数据覆盖 {cand['_coverage']:.0%} 低于 {CAP_COVERAGE:.0%}"))
    if cand["_mechanism"] is not None and cand["_mechanism"] <= CAP_MECHANISM:
        caps.append(("C", "FMEA 无对应机理词条"))
    capped_from = grade
    for cap, _why in caps:
        grade = _cap_grade(grade, cap)
    return {
        "score": round(score, 4),
        "grade": grade,
        "capped_from": capped_from if grade != capped_from else None,
        "capped": [f"{capped_from if i == 0 else caps[i-1][0]}→{cap}（{why}）"
                   for i, (cap, why) in enumerate(caps)],
        "factors": {k: (_f(v, 4) if v is not None else None) for k, v in factors.items()},
        "dropped": dropped,
        "used_weight": round(used, 4),
        "weight_sum": WEIGHT_SUM,
        "raw_weighted_on_full": round(score * used / WEIGHT_SUM, 4),
    }


# ══════════════════════════════════════════════════════════════════════════
# 候选生成
# ══════════════════════════════════════════════════════════════════════════
def _candidates(sym_rows, points, start, end):
    """从症状记录里长出候选实体。"""
    out = []
    window_label = (start, end)
    for dim, col, kind in (
        (KIND_DIM_HINT["batch"], "bolt_lot", "batch"),
        (KIND_DIM_HINT["tool"], "tool_id", "tool"),
        (KIND_DIM_HINT["operator"], "operator_id", "operator"),
        (KIND_DIM_HINT["shift"], "shift", "shift"),
    ):
        conc = _concentration(sym_rows, col, points)
        if not conc:
            continue
        # 不只取 Top1：Top3 都进候选，由打分决定排序
        counts = Counter(r.get(col) for r in sym_rows if r.get(col))
        total = sum(counts.values()) or 1
        for value, n in counts.most_common(3):
            out.append({"kind": kind, "dim": dim, "value": value, "support_n": n,
                        "share": _pct(n, total), "window": window_label,
                        "dim_from": f"kind:{kind}",
                        "_conc": _concentration(sym_rows, col, points, value=value)})
    return out[:MAX_CANDIDATES]


def _score_one(cand, ctx):
    """填 _evidence / _mechanism / _history / _temporal / _coverage / signals。"""
    kind, dim, value = cand["kind"], cand["dim"], cand["value"]
    rows, points = ctx["sym_rows"], ctx["points"]
    signals = []
    mech_hits = []

    def sig(source, detail, polarity="support"):
        signals.append({"source": source, "detail": detail, "polarity": polarity})

    # ── 各 kind 的专属证据 ──────────────────────────────────────────────
    # polarity: support=支持该嫌疑 / against=反证 / neutral=仅上下文（不计旁证数）
    if kind == "batch":
        iqc = _iqc_verdict(_iqc_for_lot(value))
        sup = _supplier_of_lot(value)
        cand["iqc"] = {**iqc, "supplier": sup}
        if iqc["n"] and iqc["n_fail"]:
            sig("iqc", f"IQC 来料检验 {iqc['n']} 项，其中 {iqc['n_fail']} 项不合格")
            worst = iqc["fails"][0]
            sig("iqc_reject",
                f"{worst['item']} 实测 {worst['actual']} 超出 "
                f"[{worst['lower']}, {worst['upper']}]")
        elif iqc["n"]:
            sig("iqc", f"IQC 来料检验 {iqc['n']} 项全部合格", "against")
        if sup and sup.get("risk_level") == "高":
            sig("supplier_risk",
                f"{sup['name']} 风险等级 高（{sup.get('supplier_code')}）")
        elif sup and sup.get("risk_level") == "中":
            sig("supplier_risk", f"{sup['name']} 风险等级 中", "neutral")
    elif kind == "tool":
        health = _health_for(value, ctx.get("end"))
        cand["health"] = health
        if health:
            detail = (f"健康分 {health['health_first']}→{health['health_last']}"
                      f"（slope {health['slope_per_day']}/天，R² {health['r2']}）")
            degraded = bool(
                (health.get("drop") or 0) >= 5
                or health.get("breached") is True
                or (health.get("slope_per_day") or 0) <= -0.2
            )
            if degraded:
                sig("equipment_health", detail)
            else:
                sig("equipment_health", detail + "，未见劣化", "against")
        # 标定偏移：同工具在多个点上同向偏移，且偏离该点基线
        off = _tool_offset(value, ctx["start"], ctx["end"])
        cand["offset"] = off
        if off and off.get("consistent"):
            sig("calibration_offset",
                f"{off['n_points']} 个点同向偏移 {off['delta_pct']:+.2%}"
                f"（最差点 {off['worst_point']}）")
    elif kind == "operator":
        others = [r for r in rows if r.get("operator_id") != value]
        if others:
            sig("cross_person_contrast",
                f"同窗口其余 {len({r.get('operator_id') for r in others})} 人 "
                f"也有 {len(others)} 条症状记录（不是一人独有）", "against")
    # shift 无专属证据

    # ── 集中度旁证（所有 kind 通用）──────────────────────────────────────
    conc = cand.get("_conc")
    if conc and conc.get("qualifies"):
        sig("concentration",
            f"段内占比 {conc['share']:.0%}（全表基线 {conc['base_share']:.2%}，"
            f"lift {conc['lift']}×，二项 z {conc['z_binom']}）")
    elif conc and kind == "batch":
        sig("concentration",
            f"段内占比 {conc['share']:.0%}，但全表基线 {conc['base_share']:.2%}"
            f"（lift {conc['lift']}×）——批次按班次轮换属常态", "against")

    # ── 机理匹配（FMEA）：维度不预设，由命中的机理词条反推 ──────────────
    fam_part = ctx.get("part_name") or (rows[0].get("part_name") if rows else "") or ""
    fmea_rows = _fmea_for(fam_part)                  # 不按维度过滤
    sym_words = [w for code in {r.get("error_code") for r in rows if r.get("error_code")}
                 for w in ERROR_SYMPTOM.get(code, ())]
    mech = 0.0
    for fm in fmea_rows:
        cause = fm.get("failure_cause") or ""
        mode = fm.get("failure_mode") or ""
        fm_dim = fm.get("dim_category")
        targets = _cause_targets(cause)
        parts = []
        if kind in targets:
            parts.append(("cause_target", 0.45))
        elif kind == "shift" and "operator" in targets:
            parts.append(("cause_target", 0.30))
        if kind == "tool" and fm.get("equipment_id") == value:
            parts.append(("equipment_id", 0.25))
        if sym_words and any(w in mode for w in sym_words):
            parts.append(("failure_mode", 0.20))
        score = round(min(1.0, sum(w for _, w in parts)), 2)
        if score > mech:
            mech = score
        mech_hits.append({"fm_id": fm["fm_id"], "dim": fm_dim,
                          "failure_mode": fm["failure_mode"],
                          "failure_cause": fm["failure_cause"],
                          "equipment_id": fm.get("equipment_id"),
                          "cause_targets": sorted(targets),
                          "hit_on": [k for k, _ in parts], "score": score})
    mech_hits.sort(key=lambda x: -x["score"])
    if fmea_rows and mech_hits and mech_hits[0]["score"] >= 0.5:
        dim = mech_hits[0]["dim"]                    # 按机理落维
        cand["dim"] = dim
        cand["dim_from"] = f"fmea:{mech_hits[0]['fm_id']}"
    if not fmea_rows:
        mech = 0.0
        sig("fmea", f"FMEA 无「{_part_family(fam_part)}」机理词条", "neutral")
    elif mech_hits:
        best = mech_hits[0]
        sig("fmea",
            f"{best['fm_id']} {best['failure_mode']} / {best['dim']}："
            f"{best['failure_cause']}", "neutral")

    # ── 历史频次 ───────────────────────────────────────────────────────
    hist = _history(kind, dim, value, ctx)
    if hist.get("n_iqc_fail") or (hist.get("rate_ratio_vs_global") or 0) >= HISTORY_SUPPORT_REL:
        sig("history",
            f"窗口外该实体 NOK 率 {hist.get('nok_rate_hist')} vs 全表 "
            f"{hist.get('nok_rate_global')}（{hist.get('rate_ratio_vs_global')}×）"
            + (f"、{hist['n_iqc_fail']} 条 IQC 不合格" if hist.get("n_iqc_fail") else ""))
    elif hist.get("n_nok_hist"):
        sig("history",
            f"窗口外 NOK 率与全表持平（{hist.get('rate_ratio_vs_global')}×，"
            f"{hist.get('n_nok_hist')}/{hist.get('n_hist')}），无异常富集", "neutral")

    # ── 时间对齐 ───────────────────────────────────────────────────────
    temporal = _temporal(kind, cand, ctx)
    cand["signals"] = signals

    # ── 覆盖度（必须在 signals 就位之后算）────────────────────────────────
    coverage, cov_detail = _coverage(kind, cand, ctx)

    cand["mechanism"] = {"score": mech, "hits": mech_hits}
    cand["_mechanism"] = mech
    cand["_history"] = hist["score"]
    hist_public = {k: v for k, v in hist.items() if k != "score"}
    cand["history"] = hist_public
    cand["_temporal"] = temporal["score"]
    cand["temporal"] = temporal
    cand["_coverage"] = coverage
    cand["coverage"] = cov_detail
    sup_n = sum(1 for s in signals if s.get("polarity") == "support")
    aga_n = sum(1 for s in signals if s.get("polarity") == "against")
    penalty = max(AGAINST_FLOOR, 1.0 - AGAINST_UNIT * aga_n)
    base_ev = 0.4 * _n_score(cand["support_n"]) + 0.6 * _corr_score(sup_n)
    cand["_evidence"] = round(base_ev * penalty, 4)
    cand["_strength"] = round(
        max(0.01, _n_score(cand["support_n"]) * _corr_score(sup_n) * penalty), 4)
    cand["_n_support"] = sup_n
    cand["_n_against"] = aga_n
    cand["_penalty"] = round(penalty, 3)
    return cand


def _tool_offset(tool_id, start, end):
    """同工具在多个点的均值相对各点历史基线的偏移（标定漂移的典型指纹）。"""
    if not tool_id or not start:
        return None
    sql = (f"SELECT point_id, AVG(final_torque) AS m, COUNT(*) AS c FROM {TABLE} "
           "WHERE tool_id = %s AND ts BETWEEN %s AND %s GROUP BY point_id")
    win = jac_db.query(sql, [tool_id, start, end], limit=None)
    if not win:
        return None
    base = jac_db.query(
        f"SELECT point_id, AVG(final_torque) AS m FROM {TABLE} "
        "WHERE tool_id = %s AND (ts < %s OR ts > %s) GROUP BY point_id",
        [tool_id, start, end], limit=None,
    )
    base_map = {r["point_id"]: float(r["m"]) for r in base if r["m"] is not None}
    deltas = []
    for r in win:
        b = base_map.get(r["point_id"])
        if b and r["m"] is not None and int(r["c"]) >= MIN_SAMPLES:
            deltas.append((r["point_id"], (float(r["m"]) - b) / b))
    if not deltas:
        return None
    signs = {1 if d > 0 else -1 for _, d in deltas if abs(d) > 0.005}
    worst = max(deltas, key=lambda x: abs(x[1]))
    return {
        "n_points": len(deltas),
        "consistent": len(deltas) >= 2 and len(signs) == 1,
        "same_sign": len(signs) == 1,
        "delta_pct": _f(sum(d for _, d in deltas) / len(deltas), 4),
        "worst_point": worst[0],
        "worst_delta_pct": _f(worst[1], 4),
        "points": [[p, _f(d, 4)] for p, d in deltas],
    }


def _history(kind, dim, value, ctx):
    """历史频次：用**窗口外 NOK 率 vs 全表 NOK 率**，不能用绝对条数。

    拧紧表 23 万行、NOK 率约 0.5%，任何一个人/班次/工具窗口外都轻松有几百条
    NOK。用绝对条数打分会让"所有候选都一样高"，等于没算。
    """
    start, end = ctx["start"], ctx["end"]
    col = {"batch": "bolt_lot", "tool": "tool_id", "equipment": "tool_id",
           "operator": "operator_id", "shift": "shift"}.get(kind)
    n_nok = n_hist = 0
    n_iqc_fail = 0
    if col:
        row = jac_db.query_one(
            f"SELECT SUM(status_code = 'NOK') AS nok, COUNT(*) AS n FROM {TABLE} "
            f"WHERE {col} = %s AND NOT (ts BETWEEN %s AND %s)",
            [value, start, end],
        ) or {}
        n_nok, n_hist = int(row.get("nok") or 0), int(row.get("n") or 0)
    if kind == "batch":
        n_iqc_fail = _iqc_verdict(_iqc_for_lot(value))["n_fail"]
    global_rate = _global_nok_rate()
    rate = (n_nok / n_hist) if n_hist else None
    rel = (rate / global_rate) if (rate is not None and global_rate) else None
    event_score = min(1.0, rel / 3.0) if rel is not None else 0.0
    fmea_freq = 0
    for fm in _fmea_for(ctx.get("part_name") or ""):
        fmea_freq = max(fmea_freq, int(fm.get("history_freq") or 0))
    fmea_score = min(1.0, fmea_freq / 6.0)
    if n_iqc_fail:
        event_score = min(1.0, event_score + 0.3)
    return {
        "n_nok_hist": n_nok,
        "n_hist": n_hist,
        "nok_rate_hist": round(rate, 5) if rate is not None else None,
        "nok_rate_global": round(global_rate, 5) if global_rate else None,
        "rate_ratio_vs_global": round(rel, 2) if rel is not None else None,
        "n_iqc_fail": n_iqc_fail,
        "fmea_history_freq": fmea_freq,
        "score": round(0.7 * event_score + 0.3 * fmea_score, 4),
    }


def _temporal(kind, cand, ctx):
    start_dt = _to_dt(ctx["start"])
    evidence_dt = None
    evidence_what = None
    if kind == "batch":
        iqc = cand.get("iqc") or {}
        evidence_dt = _to_dt(iqc.get("latest_date"))
        evidence_what = "IQC 检验日"
    elif kind == "tool":
        health = cand.get("health")
        if health:
            evidence_dt = _to_dt(health["last_date"])
            evidence_what = "设备健康快照日"
    elif kind in ("operator", "shift"):
        evidence_dt = start_dt
        evidence_what = "异常窗口本身"
    lag_days = None
    if evidence_dt and start_dt:
        lag_days = (start_dt - evidence_dt).total_seconds() / 86400.0
    return {
        "evidence_what": evidence_what,
        "evidence_time": evidence_dt.strftime(TS_FMT) if evidence_dt else None,
        "window_start": ctx["start"],
        "lag_days": _f(lag_days, 2),
        "usable_as_upstream": (lag_days is not None and lag_days >= -1),
        "score": _lag_factor(lag_days),
    }


def _coverage(kind, cand, ctx):
    expected = {
        "batch": ["iqc", "concentration", "fmea", "supplier"],
        "tool": ["equipment_health", "concentration", "fmea", "offset"],
        "operator": ["concentration", "cross_person_contrast", "fmea"],
        "shift": ["concentration", "fmea"],
        "env": ["env_series", "fmea"],
    }.get(kind, ["concentration", "fmea"])
    have = {s["source"] for s in cand.get("signals") or []}
    alias = {"iqc_reject": "iqc", "calibration_offset": "offset", "history": None}
    have = {alias.get(h, h) for h in have}
    have.discard(None)
    if kind == "batch" and (cand.get("iqc") or {}).get("supplier"):
        have.add("supplier")
    got = [e for e in expected if e in have]
    return round(len(got) / len(expected), 4), {
        "expected": expected, "available": got,
        "missing": [e for e in expected if e not in have],
    }


def _env_candidate(ctx):
    """工况层：环境温湿度与该点扭矩的相关性（只有车门线有数据）。"""
    point = (ctx["points"] or [ctx.get("point_id") or ""])[0]
    series = _env_series(point, ctx["start"], ctx["end"])
    if not series or not series.get("available"):
        return None
    return {
        "kind": "env", "dim": "工况层",
        "value": "+".join(sorted(series["params"])),
        "support_n": series.get("n", 0),
        "share": None,
        "env": series,
        "signals": [{"source": "env_series", "detail":
                     "、".join(f"{k} 均值 {v['mean']}" for k, v in series["params"].items())}],
        "_env_note": "环境序列与该点扭矩未做逐日相关（样本点不足以给方向）",
    }


# ══════════════════════════════════════════════════════════════════════════
# 子命令
# ══════════════════════════════════════════════════════════════════════════
def _diagnose(args):
    rows = _fetch(args)
    if not rows:
        return jac_cli.fail(
            "窗口内没有拧紧记录", kind="empty_window",
            hint="检查 --point-id/--date/--start/--end 是否落在 2026-08-12 ~ 2026-11-12 生产日内",
        )
    sym, basis = _symptom(args, rows)
    points = sorted({r["point_id"] for r in sym})
    start, end, label = _resolve_window(args)
    ctx = {
        "sym_rows": sym, "points": points, "start": start or sym[0]["ts"].strftime(TS_FMT),
        "end": end or sym[-1]["ts"].strftime(TS_FMT),
        "point_id": points[0] if len(points) == 1 else None,
        "part_name": (sym[0].get("part_name") or ""),
        "metric": _metric_of(args),
    }
    cands = _candidates(sym, points, ctx["start"], ctx["end"])
    env_cand = _env_candidate(ctx)
    if env_cand:
        cands.append(env_cand)
    if not cands:
        return jac_cli.fail("症状记录里没有可归因的维度取值", kind="no_candidates",
                            hint="检查 bolt_lot / tool_id / operator_id 是否为空")

    scored = []
    for c in cands:
        if c["kind"] == "env":
            continue
        scored.append(_score_one(c, ctx))
    scored.sort(key=lambda c: -c["_strength"])

    ranked = []
    for i, c in enumerate(scored):
        runner_up = scored[i + 1]["_strength"] if i + 1 < len(scored) else None
        combo = _combine(c, runner_up)
        ranked.append({**c, "rank_input": combo})
    ranked.sort(key=lambda x: (-x["rank_input"]["score"], DIMS.index(x["dim"]), -x["support_n"]))

    if env_cand:
        env_cand = _score_env(env_cand, ctx, ranked)
        ranked.append(env_cand)

    top = ranked[0] if ranked else None
    metric_vals = [float(r[ctx["metric"]]) for r in sym if r.get(ctx["metric"]) is not None]
    tgt = [float(r["target_torque"]) for r in sym if r.get("target_torque") is not None]
    base_desc = None
    if metric_vals:
        base_desc = jac_stats.describe(metric_vals)

    return jac_cli.ok(
        {
            "symptom": {
                "basis": basis,
                "window": label,
                "n_records": len(sym),
                "n_window_records": len(rows),
                "points": points,
                "part_names": sorted({r.get("part_name") for r in sym if r.get("part_name")}),
                "error_codes": [[k, v] for k, v in
                                Counter(r.get("error_code") for r in sym).most_common()],
                "metric": ctx["metric"],
                "metric_stats": {
                    "n": base_desc["n"], "mean": _f(base_desc["mean"]),
                    "sigma": _f(base_desc["sigma"]), "min": _f(base_desc["min"]),
                    "max": _f(base_desc["max"]),
                } if base_desc else None,
                "target_torque": _f(sum(tgt) / len(tgt), 3) if tgt else None,
                "mean_shift_vs_target_pct": _f(
                    (base_desc["mean"] - sum(tgt) / len(tgt)) / (sum(tgt) / len(tgt)), 4
                ) if (base_desc and tgt) else None,
            },
            "verdict": {
                "top_dim": top["dim"] if top else None,
                "top_entity": top["value"] if top else None,
                "top_grade": top["rank_input"]["grade"] if top else None,
                "top_score": top["rank_input"]["score"] if top else None,
                "top1_hypothesis": _hypothesis(top) if top else None,
            },
            "candidates": [_public(c) for c in ranked],
            "dim_ranking": _dim_ranking(ranked),
            "grades": {g: sum(1 for c in ranked if c["rank_input"]["grade"] == g)
                       for g in "ABCD"},
            "weights": WEIGHTS,
            "weight_sum": WEIGHT_SUM,
            "excluded_sources": ["mes_trace_link.conclusion（人工标注答案，不作为证据）"],
            "boundary": BOUNDARY,
            "caveats": CAVEATS,
        },
    )


def _score_env(env_cand, ctx, ranked):
    """工况层候选：数据有，但没做逐日相关 → 只能作旁证，永不带高分。"""
    mech = 0.0
    hits = []
    for fm in _fmea_for(ctx.get("part_name") or "", "工况层"):
        cause = fm.get("failure_cause") or ""
        if any(k in cause for k in DIM_KEYWORDS["工况层"]):
            mech = max(mech, 0.45)
            hits.append({"fm_id": fm["fm_id"], "dim": fm["dim_category"],
                         "failure_mode": fm["failure_mode"],
                         "failure_cause": fm["failure_cause"],
                         "equipment_id": fm.get("equipment_id"), "score": 0.45})
    env_cand.update({
        "support_n": len(ctx["sym_rows"]),
        "mechanism": {"score": mech, "hits": hits},
        "_mechanism": mech,
        "_history": 0.0,
        "history": {"n_nok_hist": 0, "n_hist": 0, "nok_rate_hist": None,
                    "nok_rate_global": None, "rate_ratio_vs_global": None,
                    "n_iqc_fail": 0, "fmea_history_freq": 0, "score": 0.0},
        "_temporal": 1.0,
        "temporal": {"evidence_what": "窗口内环境序列", "window_start": ctx["start"],
                     "lag_days": 0.0, "usable_as_upstream": True, "score": 1.0},
        "_coverage": 0.5,
        "coverage": {"expected": ["env_series", "fmea"],
                     "available": ["env_series"] + (["fmea"] if hits else []),
                     "missing": [] if hits else ["fmea"]},
        # 环境序列只说"当时环境如何"，没有任何一条证据把它和扭矩连起来
        "_evidence": 0.20,
        "_strength": 0.10,
        "_n_support": 0,
        "_n_against": 0,
        "_force_caps": [["C", "只有环境均值，未与扭矩做逐日相关，只能作工况层旁证"]],
    })
    best_other = max((c["_strength"] for c in ranked), default=None)
    env_cand["rank_input"] = _combine(env_cand, best_other)
    return env_cand


def _hypothesis(cand):
    dim, value = cand["dim"], cand["value"]
    best = (cand.get("mechanism") or {}).get("hits") or []
    best = sorted(best, key=lambda x: -x["score"])
    cause = best[0]["failure_cause"] if best else None
    kind = cand["kind"]
    text = {
        "batch": f"{dim}：批次 {value} 来料特性偏移",
        "tool": f"{dim}：工具 {value} 本体/标定异常",
        "operator": f"{dim}：操作员 {value} 作业方式偏差",
        "shift": f"{dim}：{value} 班作业条件偏差",
        "env": f"{dim}：环境条件偏移（{value}）",
    }.get(kind, f"{dim}：{value}")
    if cause:
        text += f"——机理词条「{cause}」"
    return text


def _dim_ranking(ranked):
    best = {}
    for c in ranked:
        d = c["dim"]
        s = c["rank_input"]["score"]
        if d not in best or s > best[d]["score"]:
            best[d] = {"dim": d, "entity": c["value"], "score": s,
                       "grade": c["rank_input"]["grade"], "tip": DIM_TIP[d]}
    return sorted(best.values(), key=lambda x: -x["score"])


def _public(cand):
    combo = cand["rank_input"]
    out = {
        "dim": cand["dim"],
        "kind": cand["kind"],
        "entity": cand["value"],
        "support_n": cand["support_n"],
        "share": cand.get("share"),
        "score": combo["score"],
        "grade": combo["grade"],
        "grade_label": GRADE_LABEL[combo["grade"]],
        "capped_from": combo.get("capped_from"),
        "capped": combo.get("capped") or [],
        "factors": combo["factors"],
        "factor_tip": FACTOR_TIP,
        "dropped_factors": combo["dropped"],
        "signals": cand.get("signals") or [],
        "mechanism": cand.get("mechanism") or {},
        "history": cand.get("history"),
        "temporal": cand.get("temporal"),
        "coverage": cand.get("coverage"),
    }
    for key in ("concentration", "offset", "health", "env"):
        if cand.get(key) is not None:
            out[key] = cand[key]
    if cand.get("iqc"):
        iqc = cand["iqc"]
        out["iqc"] = {
            "n": iqc["n"], "n_fail": iqc["n_fail"], "items": iqc["items"],
            "latest_date": iqc["latest_date"], "fails": iqc["fails"][:5],
            "friction_values": iqc["friction"][:6], "supplier": iqc.get("supplier"),
        }
    return out


def _grade_hint(data):
    v = (data or {}).get("verdict") or {}
    return f"{v.get('top_grade')} {v.get('top_dim')} {v.get('top_entity')}"


# ── batch ────────────────────────────────────────────────────────────────
def _batch(args):
    lots = []
    if getattr(args, "lot", None):
        lots = [args.lot]
    else:
        days = int(getattr(args, "days", 0) or 90) or 90
        start = (_anchor() - timedelta(days=days)).strftime(TS_FMT)
        lots = [r["bolt_lot"] for r in jac_db.query(
            f"SELECT DISTINCT bolt_lot FROM {TABLE} WHERE ts >= %s AND bolt_lot IS NOT NULL "
            "ORDER BY bolt_lot", [start], limit=None)]
    if not lots:
        return jac_cli.fail("没有可用批次", kind="empty_window")
    out = []
    for lot in lots:
        iqc = _iqc_verdict(_iqc_for_lot(lot))
        sup = _supplier_of_lot(lot)
        usage = jac_db.query(
            f"SELECT COUNT(*) AS c, COUNT(DISTINCT vin) AS v, COUNT(DISTINCT point_id) AS p, "
            f"MIN(ts) AS t0, MAX(ts) AS t1, SUM(status_code='NOK') AS nok FROM {TABLE} "
            "WHERE bolt_lot = %s", [lot], limit=None)[0]
        out.append({
            "lot": lot,
            "iqc": {k: v for k, v in iqc.items() if k != "friction"} | {
                "friction_min": _f(min(iqc["friction"]), 4) if iqc["friction"] else None,
                "friction_max": _f(max(iqc["friction"]), 4) if iqc["friction"] else None,
            },
            "supplier": sup,
            "usage": {
                "n_records": int(usage["c"]), "n_vin": int(usage["v"]),
                "n_points": int(usage["p"]),
                "first_ts": str(usage["t0"]), "last_ts": str(usage["t1"]),
                "n_nok": int(usage["nok"] or 0),
                "nok_rate": _pct(int(usage["nok"] or 0), int(usage["c"])),
            },
            "verdict": "rejected_incoming" if iqc["n_fail"] else (
                "ok_incoming" if iqc["n"] else "no_iqc_record"),
        })
    out.sort(key=lambda x: (-x["iqc"]["n_fail"], -x["usage"]["n_nok"]))
    return jac_cli.ok({"n_lots": len(out), "lots": out,
                       "note": "IQC 判据按 judge_result 去空格做防御式比对；实测取值只有 合格/不合格"}, )


# ── tool / equipment ─────────────────────────────────────────────────────
def _tool(args):
    equip = getattr(args, "equipment_id", None) or getattr(args, "tool_id", None)
    if equip:
        health = _health_for(equip, getattr(args, "end", None))
        if not health:
            valid = sorted({r["equipment_id"] for r in jac_db.query(
                "SELECT DISTINCT equipment_id FROM mes_equipment_health", limit=None)})
            return jac_cli.fail(
                f"设备 {equip} 没有健康快照", kind="bad_input",
                hint=f"可选设备 {valid}")
        start, end, label = _resolve_window(args)
        if not start:
            start = health["first_date"] + " 00:00:00"
            end = health["last_date"] + " 23:59:59"
        offset = _tool_offset(equip, start, end)
        nok = jac_db.query(
            f"SELECT error_code, COUNT(*) AS c FROM {TABLE} WHERE tool_id = %s "
            "AND ts BETWEEN %s AND %s GROUP BY error_code ORDER BY c DESC",
            [equip, start, end], limit=None)
        serves = [{"point_id": pid, **(p or {})}
                  for pid, p in jac_dict.points().items() if (p or {}).get("tool_id") == equip]
        fmea = [{"fm_id": f["fm_id"], "failure_mode": f["failure_mode"],
                 "failure_cause": f["failure_cause"], "dim": f["dim_category"],
                 "rpn": f["rpn"], "history_freq": f["history_freq"]}
                for f in _fmea_all() if f.get("equipment_id") == equip]
        fmea += [{"fm_id": f["fm_id"], "failure_mode": f["failure_mode"],
                  "failure_cause": f["failure_cause"], "dim": f["dim_category"],
                  "rpn": f["rpn"], "history_freq": f["history_freq"]}
                 for f in _fmea_all()
                 if f.get("equipment_id") != equip
                 and any(_part_family(p.get("part_name") or "") in (f["failure_mode"] or "")
                         for p in serves)]
        degradation = bool(
            health["slope_per_day"] is not None and health["slope_per_day"] < -0.05
            and (health["r2"] or 0) >= 0.5
        )
        return jac_cli.ok({
            "equipment_id": equip,
            "window": label,
            "health": health,
            "degradation_detected": degradation,
            "offset": offset,
            "error_codes": [[r["error_code"], int(r["c"])] for r in nok],
            "serves_points": [p["point_id"] for p in serves],
            "fmea": fmea[:8],
            "hypotheses": _tool_hypotheses(health, offset, degradation),
            "boundary": BOUNDARY,
        })
    # 无指定设备 → 全设备排名
    rows = jac_db.query(
        "SELECT DISTINCT equipment_id FROM mes_equipment_health", limit=None)
    snaps = []
    for r in rows:
        h = _health_for(r["equipment_id"])
        if h:
            snaps.append(h)
    snaps.sort(key=lambda h: (h["health_last"] if h["health_last"] is not None else 999))
    return jac_cli.ok({
        "n_equipment": len(snaps),
        "n_degraded": sum(1 for h in snaps if h["breached"]),
        "equipment": snaps[: int(getattr(args, "limit", 50) or 50)],
        "note": "breached 只在 degrade_metric 含'温'时判断（当前值与阈值同向比较）",
    })


def _tool_hypotheses(health, offset, degradation):
    out = []
    if health and health.get("breached"):
        out.append({"dim": "硬件层", "text":
                    f"{health['degrade_metric']} {health['current_value']} 超阈值 "
                    f"{health['threshold_value']}，FMEA 对应「{health['root_cause_cat']}」",
                    "evidence": "mes_equipment_health"})
    if degradation:
        out.append({"dim": "硬件层", "text":
                    f"健康分以 {health['slope_per_day']}/天 下滑（R² {health['r2']}），"
                    "符合渐进磨损而非一次性故障", "evidence": "health 趋势"})
    if offset and offset.get("consistent") and abs(offset.get("delta_pct") or 0) > 0.03:
        out.append({"dim": "参数层", "text":
                    f"{offset['n_points']} 个点同向偏移 {offset['delta_pct']:+.2%}，"
                    "符合标定漂移（跨点一致 → 不是零件问题）", "evidence": "同工具跨点均值"})
    if not out:
        out.append({"dim": None, "text": "无退化与标定偏移证据", "evidence": "-"})
    return out


# ── operator ─────────────────────────────────────────────────────────────
def _operator(args):
    who = getattr(args, "operator_id", None)
    start, end, label = _resolve_window(args)
    if not who:
        rows = jac_db.query(
            f"SELECT operator_id, COUNT(*) AS c, SUM(status_code='NOK') AS nok FROM {TABLE} "
            "GROUP BY operator_id ORDER BY nok DESC", limit=None)
        return jac_cli.ok({
            "n_operators": len(rows),
            "operators": [{"operator_id": r["operator_id"], "n_records": int(r["c"]),
                           "n_nok": int(r["nok"] or 0),
                           "nok_rate": _pct(int(r["nok"] or 0), int(r["c"]))} for r in rows],
            "note": "全厂 NOK 率只作背景；判断某人有问题必须用同点基线 + 跨人反证（见 --operator-id）",
        })
    if not start:
        start = (_anchor() - timedelta(days=30)).strftime(TS_FMT)
        end = "2099-01-01 00:00:00"
        label = f"最近 30 天 ~ {start}"
    own = jac_db.query(
        f"SELECT point_id, COUNT(*) AS c, AVG(final_torque) AS m, SUM(status_code='NOK') AS nok, "
        "SUM(error_code='E-LOW') AS low, SUM(error_code='E-HIGH') AS high "
        f"FROM {TABLE} WHERE operator_id = %s AND ts BETWEEN %s AND %s GROUP BY point_id",
        [who, start, end], limit=None)
    peers = jac_db.query(
        f"SELECT point_id, operator_id, COUNT(*) AS c, AVG(final_torque) AS m, "
        "SUM(status_code='NOK') AS nok "
        f"FROM {TABLE} WHERE ts BETWEEN %s AND %s AND operator_id <> %s "
        "GROUP BY point_id, operator_id", [start, end, who], limit=None)
    peer_map: dict[str, list] = defaultdict(list)
    for r in peers:
        peer_map[r["point_id"]].append(r)
    detail = []
    for r in own:
        pid = r["point_id"]
        pm = [float(x["m"]) for x in peer_map.get(pid, []) if x["m"] is not None]
        mine = float(r["m"]) if r["m"] is not None else None
        detail.append({
            "point_id": pid,
            "n_records": int(r["c"]),
            "n_nok": int(r["nok"] or 0),
            "nok_rate": _pct(int(r["nok"] or 0), int(r["c"])),
            "mean_torque": _f(mine, 3),
            "peer_mean_torque": _f(sum(pm) / len(pm), 3) if pm else None,
            "delta_vs_peers": _f(mine - sum(pm) / len(pm), 3) if (mine and pm) else None,
            "n_peers": len(pm),
        })
    detail.sort(key=lambda x: -(x["n_nok"]))
    return jac_cli.ok({
        "operator_id": who,
        "window": label,
        "points": detail,
        "totals": {
            "n_records": sum(d["n_records"] for d in detail),
            "n_nok": sum(d["n_nok"] for d in detail),
        },
        "action_order_checkable": False,
        "action_order_note": (
            "mes_tightening_result.tighten_seq 全表恒为 1，无法还原拧紧顺序；"
            "'未按对角顺序'类原因只能靠现场复拧验证，最高给 C 级"
        ),
        "boundary": BOUNDARY,
    })


# ── fmea（离线）─────────────────────────────────────────────────────────
def _fmea_cmd(args):
    rows = _fmea_all()
    dim = getattr(args, "dim", None)
    equip = getattr(args, "equipment_id", None)
    key = getattr(args, "keyword", None)
    if dim:
        rows = [r for r in rows if r["dim_category"] == dim]
    if equip:
        rows = [r for r in rows if r["equipment_id"] == equip]
    if key:
        rows = [r for r in rows
                if key in (r["failure_mode"] or "") or key in (r["failure_cause"] or "")
                or key in (r["process_name"] or "")]
    rows = sorted(rows, key=lambda r: -int(r["rpn"] or 0))
    return jac_cli.ok({
        "n": len(rows),
        "dims": [[d, sum(1 for r in _fmea_all() if r["dim_category"] == d)] for d in DIMS],
        "entries": [_fmea_public(r) for r in rows],
        "note": "FMEA 是机理词库，不是证据；用它的 dim_category 与 failure_cause 去校核数据证据",
    })


def _fmea_public(r):
    return {
        "fm_id": r["fm_id"], "process": r["process_name"],
        "equipment_id": r["equipment_id"], "failure_mode": r["failure_mode"],
        "failure_cause": r["failure_cause"], "dim": r["dim_category"],
        "effect": r.get("effect"), "rpn": r.get("rpn"),
        "s_o_d": [r.get("severity_s"), r.get("occurrence_o"), r.get("detection_d")],
        "detect_method": r.get("detect_method"),
        "control_measure": r.get("control_measure"),
        "history_freq": r.get("history_freq"),
    }


# ── env ──────────────────────────────────────────────────────────────────
def _env(args):
    point = getattr(args, "point_id", None) or "LH-09"
    start, end, label = _resolve_window(args)
    if not start:
        start = (_anchor() - timedelta(days=7)).strftime(TS_FMT)
        end = (_anchor() + timedelta(days=1)).strftime(TS_FMT)
        label = f"最近 7 天 ~ {start}"
    series = _env_series(point, start, end)
    if not series or not series.get("available"):
        return jac_cli.fail(
            "该点所属生产线没有环境时序数据", kind="no_data",
            hint="mes_env_metric 只有 总装-车门线（P-TMT 环境温度 / P-HMT 环境湿度），"
                 "且必须过滤 _field=='value'（status 字段是字符串，混一起会 schema 冲突）",
            detail=series,
        )
    return jac_cli.ok({"point_id": point, "window": label, "env": series,
                       "dim": "工况层",
                       "note": "环境只到'有没有偏移'，不单独构成根因；需与机理词条同时成立"})


# ── check ────────────────────────────────────────────────────────────────
GROUND_TRUTH = [
    {"gt_id": "GT-01", "name": "锁体扭矩偏低 12%~17%", "dim": "参数层",
     "expect": {"kind": "batch", "value": "LOT-2610-B"},
     "args": ["--point-id", "LH-09", "--start", "2026-11-03 06:31:00",
              "--end", "2026-11-03 09:03:00"],
     "truth_cause": "螺栓摩擦系数由 0.12 升至 0.161，同扭矩下预紧力不足",
     "certainty": "100%"},
    {"gt_id": "GT-02", "name": "锁体/升降器点滑牙，峰值骤降", "dim": "硬件层",
     "expect": {"kind": "tool", "value": "TQ-014"},
     "args": ["--error-code", "E-SLIP", "--start", "2026-11-05 06:00:00",
              "--end", "2026-11-05 18:00:00"],
     "truth_cause": "套筒内六角磨损导致打滑",
     "certainty": "100%"},
    {"gt_id": "GT-03", "name": "铰链点扭矩偏高 4%~13%", "dim": "参数层",
     "expect": {"kind": "tool", "value": "TQ-011"},
     "args": ["--start", "2026-11-07 06:00:00", "--end", "2026-11-07 17:00:00",
              "--error-code", "E-HIGH"],
     "truth_cause": "工具标定偏移 2.1%",
     "certainty": "100%"},
    {"gt_id": "GT-04", "name": "升降器点扭矩偏低约 15%", "dim": "运维层",
     "expect": {"kind": "operator", "value": "OP-1026"},
     "args": ["--point-id", "LR-12", "--start", "2026-11-09 15:00:00",
              "--end", "2026-11-09 17:00:00"],
     "truth_cause": "操作员未按对角顺序拧紧（新员工）",
     "certainty": "100%"},
    {"gt_id": "GT-05", "name": "TQ-026 轴端温度 38℃→47℃", "dim": "硬件层",
     "expect": {"kind": "tool", "value": "TQ-026"},
     "args": ["--equipment-id", "TQ-026"],
     "truth_cause": "轴端轴承磨损导致摩擦发热",
     "certainty": "90%"},
]


def _check(args):
    results = []
    for gt in GROUND_TRUTH:
        try:
            if gt["gt_id"] == "GT-05":
                got = _check_gt05(gt)
            else:
                got = _check_gt_diagnose(gt)
        except Exception as exc:                        # noqa: BLE001
            got = {"gt_id": gt["gt_id"], "ok": False, "error": f"{type(exc).__name__}: {exc}"}
        results.append(got)
    hits = sum(1 for r in results if r.get("top1_hit"))
    top3 = sum(1 for r in results if r.get("top3_hit"))
    problems = [f"{r['gt_id']} Top1 未命中：期望 {r.get('expect')} 实得 {r.get('got')}"
                for r in results if not r.get("top1_hit")]
    return jac_cli.ok({
        "status": "ok" if not problems else "drift",
        "n_cases": len(results),
        "top1_hits": hits,
        "top3_hits": top3,
        "top3_accuracy": round(top3 / len(results), 4),
        "problems": problems,
        "cases": results,
        "isolation": {
            "trace_link_used": False,
            "note": "五条真值全部只用 IQC / equipment_health / 集中度 / FMEA 四类可复算证据得出，"
                    "未读 mes_trace_link.conclusion",
        },
    })


def _check_gt_diagnose(gt):
    ns = argparse.Namespace(
        point_id=None, error_code=None, date=None, start=None, end=None,
        days=0, metric="torque", limit=50, json=True, verbose=False,
    )
    argv = gt["args"]
    i = 0
    while i < len(argv):
        key = argv[i].lstrip("-").replace("-", "_")
        setattr(ns, key, argv[i + 1])
        i += 2
    ns.days = 0
    data = _diagnose(ns)
    ranked = data["data"]["candidates"]
    got = [(c["kind"], c["entity"]) for c in ranked[:3]]
    exp = (gt["expect"]["kind"], gt["expect"]["value"])
    top1 = got[0] == exp
    return {
        "gt_id": gt["gt_id"], "name": gt["name"], "truth_dim": gt["dim"],
        "truth_cause": gt["truth_cause"], "certainty": gt["certainty"],
        "expect": list(exp),
        "got": [list(g) for g in got],
        "top1_hit": top1,
        "top3_hit": exp in got,
        "top1_grade": ranked[0]["grade"],
        "top1_score": ranked[0]["score"],
        "top1_dim": ranked[0]["dim"],
        "dim_hit": ranked[0]["dim"] == gt["dim"],
        "verdict": data["data"]["verdict"]["top1_hypothesis"],
        "n_candidates": len(ranked),
    }


def _check_gt05(gt):
    ns = argparse.Namespace(equipment_id="TQ-026", tool_id=None, start=None,
                            end=None, days=0, date=None, limit=50, json=True)
    data = _tool(ns)
    d = data["data"]
    h = d["health"]
    hyp = d["hypotheses"][0]
    hit = bool(h["breached"] and h["degrade_metric"] and "温" in str(h["degrade_metric"]))
    return {
        "gt_id": gt["gt_id"], "name": gt["name"], "truth_dim": gt["dim"],
        "truth_cause": gt["truth_cause"], "certainty": gt["certainty"],
        "expect": ["tool", gt["expect"]["value"]],
        "got": [["tool", d["equipment_id"]]],
        "top1_hit": hit and hyp.get("dim") == "硬件层",
        "top3_hit": hit and hyp.get("dim") == "硬件层",
        "top1_grade": "A" if hit else "D",
        "top1_score": None,
        "top1_dim": hyp.get("dim"),
        "dim_hit": hyp.get("dim") == gt["dim"],
        "verdict": hyp.get("text"),
        "n_candidates": 1,
        "detail": {"current": h["current_value"], "threshold": h["threshold_value"],
                   "health": h["health_last"], "slope": h["slope_per_day"], "r2": h["r2"]},
    }


# ══════════════════════════════════════════════════════════════════════════
# CLI
# ══════════════════════════════════════════════════════════════════════════
def build_parser():
    parser = jac_cli.build_parser(
        "四维根因分析（参数层/硬件层/运维层/工况层）", with_common=False)
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="<子命令>")

    def window(p):
        p.add_argument("--date", help="某一天（等价 --start 00:00:00 --end 23:59:59）")
        p.add_argument("--start", help="窗口起点 YYYY-MM-DD[ HH:MM:SS]")
        p.add_argument("--end", help="窗口终点")
        return p

    p = sub.add_parser("diagnose", parents=[jac_cli.common_parent()],
                       help="给一个异常，排四维嫌疑 + 可信度")
    p.add_argument("--point-id", dest="point_id", help="拧紧点号，如 LH-09")
    p.add_argument("--error-code", dest="error_code", help="错误码，如 E-LOW / E-SLIP / E-HIGH")
    p.add_argument("--metric", default="torque", choices=["torque", "peak", "angle"],
                   help="症状量：torque=final_torque（默认）/ peak=peak_torque / angle")
    window(p)
    p.set_defaults(days=30, func=_diagnose)

    p = sub.add_parser("batch", parents=[jac_cli.common_parent()],
                       help="批次/来料专查（IQC + 供应商画像 + 用量）")
    p.add_argument("--lot", help="批次号，如 LOT-2610-B；不给则列出近 --days 天全部批次")
    p.set_defaults(days=90, func=_batch)

    p = sub.add_parser("tool", parents=[jac_cli.common_parent()],
                       help="工具/设备专查（健康轨迹 + 标定偏移 + FMEA）")
    p.add_argument("--equipment-id", dest="equipment_id", help="设备号，如 TQ-026")
    p.add_argument("--tool-id", dest="tool_id", help="同 --equipment-id（别名）")
    window(p)
    p.set_defaults(days=0, func=_tool)

    p = sub.add_parser("operator", parents=[jac_cli.common_parent()],
                       help="人员专查（同点基线对比 + 跨人反证）")
    p.add_argument("--operator-id", dest="operator_id", help="操作员，如 OP-1026")
    window(p)
    p.set_defaults(days=30, func=_operator)

    p = sub.add_parser("env", parents=[jac_cli.common_parent()],
                       help="工况层：环境温湿度时序（仅车门线）")
    p.add_argument("--point-id", dest="point_id", help="用该点所属产线定位环境数据")
    window(p)
    p.set_defaults(days=7, func=_env)

    p = sub.add_parser("fmea", parents=[jac_cli.common_parent()],
                       help="FMEA 机理词库（离线，不连库）")
    p.add_argument("--dim", choices=list(DIMS), help="按维度过滤")
    p.add_argument("--equipment-id", dest="equipment_id", help="按设备过滤")
    p.add_argument("--keyword", help="在失效模式/原因/工序里搜关键词")
    p.set_defaults(days=0, func=_fmea_cmd)

    p = sub.add_parser("check", parents=[jac_cli.common_parent()],
                       help="五条真值回归 + 口径自检")
    p.set_defaults(days=0, func=_check)

    return parser


def main(argv=None):
    return jac_cli.main(
        _dispatch, description="四维根因分析（参数层/硬件层/运维层/工况层）",
        argv=argv, parser=build_parser(),
    )


def _dispatch(args):
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
