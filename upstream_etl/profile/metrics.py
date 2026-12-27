"""各维度指标计算（纯函数，便于单测）。

输入为 sources.load_sources 得到的行字典列表，输出 ``{supplier_code: {indicator_key: value}}``
以及可选的中间明细（用于 --dump-events / 诊断）。缺失值为 None（不是 0），上层会剔除并从权重重算。
"""
from __future__ import annotations

import datetime as dt
import math
import re
from collections import defaultdict
from typing import Any, Iterable

from .identity import SupplierResolver, norm_code
from .config import profile_section

_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


# ---------- 值解析小工具 ----------

def to_num(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        f = float(value)
        return None if (math.isnan(f) or math.isinf(f)) else f
    s = str(value).strip().replace(",", "")
    if not s:
        return None
    try:
        f = float(s)
    except ValueError:
        m = _NUM_RE.search(s)
        if not m:
            return None
        try:
            f = float(m.group(0))
        except ValueError:
            return None
    return None if (math.isnan(f) or math.isinf(f)) else f


def to_date(value: Any) -> dt.date | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    s = str(value).strip()
    if not s:
        return None
    m = re.match(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if not m:
        return None
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _norm_text(value: Any) -> str:
    return "" if value is None else str(value)


def _contains_any(texts: Iterable[Any], keywords: Iterable[str]) -> bool:
    kws = [str(k) for k in keywords if str(k)]
    if not kws:
        return False
    joined = " ".join(_norm_text(t) for t in texts).lower()
    return any(k.lower() in joined for k in kws)


def _deleted(row: dict[str, Any]) -> bool:
    v = row.get("del_flag")
    if v is None:
        return False
    return str(v).strip().lower() in {"1", "true", "y", "yes"}


def _is_closed(row: dict[str, Any], closed_values: set[str]) -> bool:
    if row.get("actual_completion_time") not in (None, ""):
        return True
    status = row.get("status")
    return status is not None and str(status).strip() in closed_values


class _Writer:
    """按供应商累积指标，自动登记供应商显示名。"""

    def __init__(self) -> None:
        self.data: dict[str, dict[str, Any]] = defaultdict(dict)
        self.names: dict[str, str] = {}

    def set(self, code: str, name: str | None, **kwargs: Any) -> None:
        if name and code not in self.names:
            self.names[code] = name
        self.data[code].update(kwargs)


# ---------- 1. 来料合格率 ----------

def judge_ok(value: Any, ok_keywords: Iterable[str], ng_keywords: Iterable[str]) -> bool | None:
    s = _norm_text(value).strip()
    if not s:
        return None
    low = s.lower()
    for k in ng_keywords:
        if str(k).lower() in low:
            return False
    for k in ok_keywords:
        if str(k).lower() in low:
            return True
    return None


def compute_incoming(inspections: list[dict[str, Any]], badness: list[dict[str, Any]],
                     resolver: SupplierResolver, weights: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    cfg = profile_section(weights, "incoming")
    ok_kw = cfg.get("ok_keywords") or ["合格"]
    ng_kw = cfg.get("ng_keywords") or ["不合格"]
    level_map = {str(k).upper(): str(v) for k, v in (cfg.get("defect_level_map") or {}).items()}
    critical_level = str(cfg.get("critical_level") or "致命")
    repeat_min = int(cfg.get("repeat_min_lots") or 2)
    use_aog = bool(cfg.get("use_aog_when_zero", True))

    writer = _Writer()
    lots: dict[str, dict[str, Any]] = {}       # (code, lot_key) -> info
    insp_to_lot: dict[str, tuple[str, str]] = {}
    by_supplier: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for row in inspections:
        code, name = resolver.resolve(row, table="ods_qms_incoming_inspection")
        if not code:
            continue
        by_supplier[code].append(row)
        lot_key = str(row.get("form_no") or row.get("id"))
        lk = f"{code}\u0001{lot_key}"
        info = lots.setdefault(lk, {
            "code": code, "name": name, "lot_key": lot_key,
            "judges": [], "poor": 0.0, "qualified": 0.0, "aog": 0.0,
            "material": str(row.get("code") or row.get("name") or ""),
        })
        info["judges"].append(row.get("final_judgment"))
        info["poor"] += to_num(row.get("poor_number")) or 0.0
        info["qualified"] += to_num(row.get("qualified_number")) or 0.0
        info["aog"] += to_num(row.get("aog_number")) or 0.0
        if row.get("id") is not None:
            insp_to_lot[str(row["id"])] = (code, lk)

    # 不良明细按 fb_id 关联检验主表
    bad_diag = {"badness_rows": len(badness), "matched": 0, "unmatched": 0}
    defects_by_lot_defect: dict[tuple[str, str], set[str]] = defaultdict(set)  # (lk, defect_type) -> lot keys
    critical_lots: dict[str, set[str]] = defaultdict(set)
    lot_defect_types: dict[str, set[str]] = defaultdict(set)
    for row in badness:
        fb = row.get("fb_id")
        hit = insp_to_lot.get(str(fb)) if fb is not None else None
        if not hit:
            bad_diag["unmatched"] += 1
            continue
        bad_diag["matched"] += 1
        code, lk = hit
        level_raw = _norm_text(row.get("defect_level")).strip()
        level = level_map.get(level_raw.upper(), level_raw)
        if level == critical_level:
            critical_lots[code].add(lk)
        dtype = _norm_text(row.get("defect_type")).strip() or "未知"
        lot_defect_types[lk].add(dtype)

    badness_present = len(badness) > 0

    for code, rows in by_supplier.items():
        supplier_lots = [lk for lk in lots if lk.startswith(f"{code}\u0001")]
        total = len(supplier_lots)
        if total == 0:
            continue
        ok_lots = 0
        ng_lots: list[str] = []
        poor_sum = qual_sum = aog_sum = 0.0
        for lk in supplier_lots:
            info = lots[lk]
            verdicts = [judge_ok(j, ok_kw, ng_kw) for j in info["judges"]]
            known = [v for v in verdicts if v is not None]
            # 所有判定都明确且全部为"合格"才算合格批次；含无法识别判定按不合格处理
            is_ok = bool(known) and all(known) and len(known) == len(verdicts)
            if is_ok:
                ok_lots += 1
            else:
                ng_lots.append(lk)
            poor_sum += info["poor"]
            qual_sum += info["qualified"]
            aog_sum += info["aog"]

        pass_rate = round(ok_lots / total * 100.0, 2)
        units = qual_sum + poor_sum
        if units <= 0 and use_aog and aog_sum > 0:
            units = aog_sum + poor_sum
        ppm = round(poor_sum / units * 1_000_000.0, 2) if units > 0 else None

        if badness_present:
            critical_cnt: float | None = float(len(critical_lots.get(code, set())))
            # 重复不合格率：按 (物料, 缺陷类型) 分组，NG 批次 ≥ repeat_min 视为重复
            if ng_lots:
                group_lots: dict[str, set[str]] = defaultdict(set)
                for lk in ng_lots:
                    info = lots[lk]
                    dtypes = lot_defect_types.get(lk) or {"未知"}
                    for dtype in dtypes:
                        key = f"{info['material']}\u0001{dtype}"
                        group_lots[key].add(lk)
                repeat_lots = set()
                for ls in group_lots.values():
                    if len(ls) >= repeat_min:
                        repeat_lots |= ls
                repeat_rate: float | None = round(len(repeat_lots) / len(ng_lots) * 100.0, 2)
            else:
                repeat_rate = 0.0
        else:
            critical_cnt = None
            repeat_rate = None

        writer.set(
            code, lots[supplier_lots[0]]["name"],
            iqc_pass_rate=pass_rate, iqc_ppm=ppm,
            iqc_critical_cnt=critical_cnt, iqc_repeat_rate=repeat_rate,
        )

    diag = {"badness": bad_diag, "suppliers": len(by_supplier)}
    return writer.data, {"diag": diag, "names": writer.names}


# ---------- 2. 过程能力 ----------

def compute_process(params: list[dict[str, Any]], details: list[dict[str, Any]],
                    resolver: SupplierResolver, weights: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    cfg = profile_section(weights, "process")
    min_points = int(cfg.get("min_points") or 5)
    cpk_threshold = float(cfg.get("cpk_ok_threshold") or 1.33)
    ng_kw = cfg.get("ng_conclusion_keywords") or ["不合格", "NG", "FAIL"]
    require_both = bool(cfg.get("require_both_limits_for_cpk", True))

    param_supplier: dict[str, tuple[str, str | None]] = {}
    meta: dict[str, tuple[str, str]] = {}
    for row in params:
        pid = row.get("id")
        if pid is None:
            continue
        code, name = resolver.resolve(row, table="ods_srm_process_param")
        if not code:
            continue
        param_supplier[str(pid)] = (code, name)
        meta[str(pid)] = (
            str(row.get("bom_code") or row.get("bom_name") or ""),
            str(row.get("supplier_name") or name or ""),
        )

    # 供应商 → 分组（bom + 检项）→ points
    groups: dict[str, dict[tuple[str, str], list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    names: dict[str, str | None] = {}
    for row in details:
        pid = row.get("process_param_id")
        hit = param_supplier.get(str(pid)) if pid is not None else None
        if not hit:
            continue
        code, name = hit
        names[code] = name
        bom, _ = meta.get(str(pid), ("", ""))
        item = str(row.get("check_item_name") or row.get("check_item_type") or "")
        val = to_num(row.get("detect_value"))
        lo = to_num(row.get("lower_limit"))
        hi = to_num(row.get("upper_limit"))
        conclusion = row.get("check_conclusion")
        ng = _contains_any([conclusion], ng_kw) if conclusion not in (None, "") else False
        groups[code][(bom, item)].append({"v": val, "lo": lo, "hi": hi, "ng": ng})

    out: dict[str, dict[str, Any]] = {}
    for code, group_map in groups.items():
        red = 0
        judge_cnt = 0
        cpks: list[float] = []
        any_numeric = False
        any_limit = False
        for points in group_map.values():
            nums = [p for p in points if p["v"] is not None]
            for p in points:
                v, lo, hi = p["v"], p["lo"], p["hi"]
                if lo is not None or hi is not None:
                    any_limit = True
                    if v is not None:
                        any_numeric = True
                        if (lo is not None and v < lo) or (hi is not None and v > hi):
                            red += 1
                    elif p["ng"]:
                        red += 1
                elif p["ng"]:
                    red += 1
            if len(nums) < min_points:
                continue
            vals = [p["v"] for p in nums]
            n = len(vals)
            mean = sum(vals) / n
            var = sum((x - mean) ** 2 for x in vals) / (n - 1)
            sd = math.sqrt(var)
            if sd > 0:
                judge_cnt += sum(1 for x in vals if abs(x - mean) > 3 * sd)
            los = [p["lo"] for p in nums if p["lo"] is not None]
            his = [p["hi"] for p in nums if p["hi"] is not None]
            has_lo = len(los) == len(nums)
            has_hi = len(his) == len(nums)
            if (has_lo and has_hi) if require_both else (has_lo or has_hi):
                any_numeric = True
                if sd > 0:
                    candidates = []
                    if has_lo:
                        candidates.append((mean - los[0]) / (3 * sd))
                    if has_hi:
                        candidates.append((his[0] - mean) / (3 * sd))
                    cpks.append(min(candidates))

        if not group_map:
            continue
        cpk_min = round(min(cpks), 3) if cpks else None
        cpk_ok_pct = round(sum(1 for c in cpks if c >= cpk_threshold) / len(cpks) * 100.0, 2) if cpks else None
        has_points = any(any(p["v"] is not None for p in pts) for pts in group_map.values())
        out[code] = {
            "cpk_min": cpk_min,
            "spc_red": float(red) if (has_points or any_limit or red) else None,
            "spc_judge": float(judge_cnt) if has_points else None,
            "cpk_ok_pct": cpk_ok_pct,
        }
    return out, {"names": {k: v for k, v in names.items() if v}}


# ---------- 3. 交付履约（MES） ----------

def compute_delivery(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    agg: dict[str, dict[str, float]] = defaultdict(lambda: {"n": 0.0, "ontime": 0.0, "delay": 0.0, "shortage": 0.0, "order": 0.0})
    for row in rows:
        code = norm_code(row.get("supplier_code"))
        if not code:
            continue
        a = agg[code]
        delay = to_num(row.get("delay_days"))
        a["n"] += 1.0
        if delay is not None:
            a["delay"] += delay
            if delay <= 0:
                a["ontime"] += 1.0
        else:
            a["ontime"] += 1.0  # 无延迟天数按准时处理
        a["shortage"] += to_num(row.get("shortage_qty")) or 0.0
        a["order"] += to_num(row.get("order_qty")) or 0.0
    out: dict[str, dict[str, Any]] = {}
    for code, a in agg.items():
        n = a["n"]
        if n <= 0:
            continue
        out[code] = {
            "otd_rate": round(a["ontime"] / n * 100.0, 2),
            "avg_delay_days": round(a["delay"] / n, 2),
            "shortage_rate": round(a["shortage"] / a["order"] * 100.0, 2) if a["order"] > 0 else None,
        }
    return out


# ---------- 4. 整改及时率 ----------

def compute_rectify(issues: list[dict[str, Any]], resolver: SupplierResolver,
                    snapshot: dt.date, weights: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    cfg = profile_section(weights, "rectify")
    closed_values = {str(s) for s in (cfg.get("closed_status_values") or ["2"])}
    rec_min = int(cfg.get("recurrence_min_count") or 2)

    by_supplier: dict[str, list[dict[str, Any]]] = defaultdict(list)
    names: dict[str, str | None] = {}
    for row in issues:
        code, name = resolver.resolve(row, table="ods_srm_quality_issue")
        if not code:
            continue
        names[code] = name
        by_supplier[code].append(row)

    out: dict[str, dict[str, Any]] = {}
    for code, rows in by_supplier.items():
        total = len(rows)
        closed = [r for r in rows if _is_closed(r, closed_values)]
        overdue = 0
        for r in rows:
            if _is_closed(r, closed_values):
                continue
            due = to_date(r.get("required_date")) or to_date(r.get("d8_summary_date"))
            if due and due < snapshot:
                overdue += 1
        ontime = 0
        for r in closed:
            done = to_date(r.get("actual_completion_time"))
            due = to_date(r.get("d8_summary_date")) or to_date(r.get("required_date"))
            if due is None:
                ontime += 1
            elif done is not None and done <= due:
                ontime += 1
        close_rate = round(len(closed) / total * 100.0, 2) if total else None
        ontime_rate = round(ontime / len(closed) * 100.0, 2) if closed else 100.0

        group_counts: dict[str, int] = defaultdict(int)
        for r in rows:
            key = str(r.get("problem_code") or r.get("bom_code") or "").strip()
            if key:
                group_counts[key] += 1
        recurrence = sum(1 for c in group_counts.values() if c >= rec_min)

        out[code] = {
            "rw_close_rate": close_rate,
            "rw_overdue": float(overdue),
            "rw_8d_ontime_rate": ontime_rate,
            "rw_recurrence": float(recurrence),
        }
    return out, {"names": {k: v for k, v in names.items() if v}}


# ---------- 5. 变更频次 & 6. 索赔 ----------

def compute_change_and_claim(reject_rows: list[dict[str, Any]], issues: list[dict[str, Any]],
                             inspections: list[dict[str, Any]], resolver: SupplierResolver,
                             snapshot: dt.date, weights: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    change_cfg = profile_section(weights, "change")
    claim_cfg = profile_section(weights, "claim")
    change_kw = change_cfg.get("keywords") or ["让步"]
    change_fields = change_cfg.get("fields") or ["final_mode", "decision_opinion", "disposal_opinion"]
    issue_change_kw = change_cfg.get("change_issue_keywords") or ["变更", "ECN", "ECR"]
    claim_kw = claim_cfg.get("keywords") or ["退货", "退运"]
    claim_fields = claim_cfg.get("fields") or ["final_mode", "decision_opinion", "disposal_opinion"]
    unit_by_level = {str(k): float(v) for k, v in (claim_cfg.get("unit_amount_by_level") or {}).items()}
    default_unit = float(claim_cfg.get("default_unit_amount") or 50)
    level_map = {str(k).upper(): str(v) for k, v in (profile_section(weights, "incoming").get("defect_level_map") or {}).items()}

    # 检验主表索引：form_no → 缺陷数量/等级（处理单缺省时回退）
    insp_by_form: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in inspections:
        fn = row.get("form_no")
        if fn not in (None, ""):
            insp_by_form[str(fn)].append(row)

    out: dict[str, dict[str, Any]] = defaultdict(dict)
    names: dict[str, str | None] = {}
    change_events: list[dict[str, Any]] = []
    claim_events: list[dict[str, Any]] = []

    reject_by_supplier: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in reject_rows:
        if _deleted(row):
            continue
        code, name = resolver.resolve(row, table="ods_qms_reject_disposition")
        if not code:
            continue
        names[code] = name
        reject_by_supplier[code].append(row)

    def unit_for(level_raw: Any) -> float:
        lv = _norm_text(level_raw).strip()
        lv = level_map.get(lv.upper(), lv)
        return unit_by_level.get(lv, default_unit)

    # 变更（让步接收）
    for code, rows in reject_by_supplier.items():
        concession = [r for r in rows if _contains_any([r.get(f) for f in change_fields], change_kw)]
        batches = {str(r.get("form_no") or r.get("id")) for r in concession}
        materials = {str(r.get("code") or r.get("name") or "").strip() for r in concession if (r.get("code") or r.get("name"))}
        out[code]["chg_cnt"] = float(len(batches))
        out[code]["chg_material_cnt"] = float(len(materials))
        for r in concession:
            change_events.append({
                "supplier_code": code, "source": "ods_qms_reject_disposition",
                "doc_no": r.get("form_no") or r.get("id"), "date": str(r.get("checkout_data") or ""),
                "material": r.get("code") or r.get("name"), "level": r.get("defect_level"),
                "poor_number": to_num(r.get("poor_number")), "mode": r.get("final_mode"),
                "opinion": r.get("disposal_opinion") or r.get("decision_opinion"),
            })

    # 质量问题里带变更关键词的（仅事件明细，不参与 chg_cnt 口径）
    for row in issues:
        if _contains_any([row.get("problem_scenario"), row.get("title"), row.get("problem_code")], issue_change_kw):
            code, name = resolver.resolve(row, table="ods_srm_quality_issue")
            if not code:
                continue
            change_events.append({
                "supplier_code": code, "source": "ods_srm_quality_issue",
                "doc_no": row.get("problem_code") or row.get("apply_no") or row.get("id"),
                "date": str(row.get("issue_date") or ""),
                "material": row.get("bom_code") or row.get("bom_name"),
                "level": row.get("severity"), "poor_number": None, "mode": row.get("problem_scenario"),
                "opinion": row.get("title"),
            })

    # 索赔（退货）
    srm_claim_by_supplier: dict[str, float] = defaultdict(float)
    for row in issues:
        amt = to_num(row.get("claim_amount"))
        if amt is None or amt <= 0:
            continue
        code, _ = resolver.resolve(row, table="ods_srm_quality_issue")
        if not code:
            continue
        srm_claim_by_supplier[code] += amt

    for code, rows in reject_by_supplier.items():
        return_rows = [r for r in rows if _contains_any([r.get(f) for f in claim_fields], claim_kw)]
        batches = {str(r.get("form_no") or r.get("id")) for r in return_rows}
        reject_amount = 0.0
        for r in return_rows:
            poor = to_num(r.get("poor_number"))
            level = r.get("defect_level")
            if poor is None:
                # 回退：按 checkout_number = 检验单 form_no 找主表数量
                ref = r.get("checkout_number")
                matches = insp_by_form.get(str(ref), []) if ref not in (None, "") else []
                poor = sum(to_num(m.get("poor_number")) or 0.0 for m in matches)
                if not level and matches:
                    level = matches[0].get("defect_level") or matches[0].get("final_judgment")
            reject_amount += (poor or 0.0) * unit_for(level)
            claim_events.append({
                "supplier_code": code, "source": "ods_qms_reject_disposition",
                "doc_no": r.get("form_no") or r.get("id"), "date": str(r.get("checkout_data") or ""),
                "material": r.get("code") or r.get("name"), "level": level,
                "poor_number": poor, "amount_yuan": round((poor or 0.0) * unit_for(level), 2),
                "mode": r.get("final_mode"), "opinion": r.get("disposal_opinion") or r.get("decision_opinion"),
            })
        srm_amount = srm_claim_by_supplier.get(code, 0.0)
        amount_yuan = srm_amount if srm_amount > 0 else reject_amount
        out[code]["claim_cnt"] = float(len(batches))
        out[code]["claim_amount"] = round(amount_yuan / 10000.0, 4)

    # 仅有 SRM 索赔金额、无处理单的供应商
    for code, srm_amount in srm_claim_by_supplier.items():
        if code not in out or "claim_amount" not in out[code]:
            out[code]["claim_cnt"] = float(out.get(code, {}).get("claim_cnt", 0.0))
            out[code]["claim_amount"] = round(srm_amount / 10000.0, 4)

    return {k: dict(v) for k, v in out.items()}, {
        "names": {k: v for k, v in names.items() if v},
        "change_events": change_events,
        "claim_events": claim_events,
    }
