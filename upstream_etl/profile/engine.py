"""画像计算编排：加载结果 → 身份归一 → 各维度指标 → 评分 → 报告字典。"""
from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from . import metrics as M
from .config import profile_section
from .identity import SupplierResolver, norm_code
from .scoring import compute_scores

logger = logging.getLogger("upstream_etl.profile.engine")


def compute_profile(sources: dict[str, Any], weights: dict[str, Any], *,
                    snapshot: dt.date, start: dt.date, end: dt.date,
                    supplier_filter: list[str] | None = None) -> dict[str, Any]:
    resolver = SupplierResolver()
    names: dict[str, str] = {}

    # 学习顺序：先有 name+code 的表，再 supplier_id→code，最后只有 code 的交付表
    for key in ("inspections", "process_params", "reject_dispositions", "quality_issues"):
        resolver.learn_rows(sources.get(key) or [])
    for row in sources.get("delivery") or []:
        code = norm_code(row.get("supplier_code"))
        if code:
            resolver.learn(code=code)

    warnings: list[dict[str, str]] = [w.to_dict() for w in sources.get("warnings", [])]
    diagnostics: dict[str, Any] = {"source_counts": sources.get("counts", {})}

    # 各维度指标
    inc, inc_meta = M.compute_incoming(sources.get("inspections") or [], sources.get("badness") or [], resolver, weights)
    proc, proc_meta = M.compute_process(sources.get("process_params") or [], sources.get("process_details") or [], resolver, weights)
    deliv = M.compute_delivery(sources.get("delivery") or []) if sources.get("delivery_available", True) else {}
    rect, rect_meta = M.compute_rectify(sources.get("quality_issues") or [], resolver, snapshot, weights)
    chg_claim, cc_meta = M.compute_change_and_claim(
        sources.get("reject_dispositions") or [], sources.get("quality_issues") or [],
        sources.get("inspections") or [], resolver, snapshot, weights,
    )

    diagnostics["badness_join"] = inc_meta.get("diag", {}).get("badness", {})
    diagnostics["delivery_available"] = bool(sources.get("delivery_available"))
    if sources.get("delivery_error"):
        diagnostics["delivery_error"] = sources.get("delivery_error")
    if resolver.unresolved:
        diagnostics["unresolved_rows"] = resolver.unresolved
        warnings.append({
            "code": "unresolved_suppliers",
            "message": f"存在无法解析供应商编码的行：{resolver.unresolved}",
        })

    for meta in (inc_meta, proc_meta, rect_meta, cc_meta):
        for code, name in (meta.get("names") or {}).items():
            if name and code not in names:
                names[code] = name

    all_codes: set[str] = set()
    for d in (inc, proc, deliv, rect, chg_claim):
        all_codes |= set(d.keys())

    flt = {norm_code(c) for c in (supplier_filter or []) if norm_code(c)}
    if flt:
        all_codes = {c for c in all_codes if c in flt}
        missing_filter = sorted(flt - all_codes)
        if missing_filter:
            warnings.append({
                "code": "supplier_filter_not_found",
                "message": f"过滤的供应商在窗口数据中不存在：{missing_filter}",
            })

    dims_map = [
        ("incoming", inc), ("process", proc), ("delivery", deliv),
        ("rectify", rect), ("change", chg_claim), ("claim", chg_claim),
    ]
    suppliers: list[dict[str, Any]] = []
    for code in sorted(all_codes):
        merged: dict[str, Any] = {}
        for _, dm in dims_map:
            merged.update(dm.get(code, {}))
        supplier_metrics = {
            "iqc_pass_rate": inc.get(code, {}).get("iqc_pass_rate"),
            "iqc_ppm": inc.get(code, {}).get("iqc_ppm"),
            "iqc_critical_cnt": inc.get(code, {}).get("iqc_critical_cnt"),
            "iqc_repeat_rate": inc.get(code, {}).get("iqc_repeat_rate"),
            "cpk_min": proc.get(code, {}).get("cpk_min"),
            "spc_red": proc.get(code, {}).get("spc_red"),
            "spc_judge": proc.get(code, {}).get("spc_judge"),
            "cpk_ok_pct": proc.get(code, {}).get("cpk_ok_pct"),
            "otd_rate": deliv.get(code, {}).get("otd_rate"),
            "avg_delay_days": deliv.get(code, {}).get("avg_delay_days"),
            "shortage_rate": deliv.get(code, {}).get("shortage_rate"),
            "rw_close_rate": rect.get(code, {}).get("rw_close_rate"),
            "rw_overdue": rect.get(code, {}).get("rw_overdue"),
            "rw_8d_ontime_rate": rect.get(code, {}).get("rw_8d_ontime_rate"),
            "rw_recurrence": rect.get(code, {}).get("rw_recurrence"),
            "chg_cnt": chg_claim.get(code, {}).get("chg_cnt"),
            "chg_material_cnt": chg_claim.get(code, {}).get("chg_material_cnt"),
            "claim_cnt": chg_claim.get(code, {}).get("claim_cnt"),
            "claim_amount": chg_claim.get(code, {}).get("claim_amount"),
        }
        sc = compute_scores(supplier_metrics, weights)
        supplier_warnings: list[dict[str, str]] = []
        if sc["missing_dims"]:
            supplier_warnings.append({
                "code": "missing_dims",
                "message": f"缺失维度按中性分 {80.0} 处理：{','.join(sc['missing_dims'])}",
            })
        if code.startswith("unresolved:"):
            supplier_warnings.append({"code": "unresolved_supplier", "message": "供应商编码无法解析，按临时键保留"})
        suppliers.append({
            "supplier_code": code,
            "supplier_name": names.get(code) or resolver.name_for(code) or "",
            "metrics": supplier_metrics,
            "warnings": supplier_warnings,
            **sc,
        })

    suppliers.sort(key=lambda s: (s["total_score"], s["supplier_code"]), reverse=True)

    report = {
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "snapshot_date": snapshot.isoformat(),
        "window": {"start": start.isoformat(), "end": end.isoformat(), "days": (end - start).days + 1},
        "weights_version": weights.get("version"),
        "source_counts": sources.get("counts", {}),
        "diagnostics": diagnostics,
        "warnings": warnings,
        "supplier_count": len(suppliers),
        "suppliers": suppliers,
    }
    events = {
        "change_events": cc_meta.get("change_events", []),
        "claim_events": cc_meta.get("claim_events", []),
    }
    return {"report": report, "events": events}
