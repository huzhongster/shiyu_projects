"""报告输出：JSON 主报告 + 汇总 CSV + 指标长表 CSV + 可选事件明细 CSV。"""
from __future__ import annotations

import csv
import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger("upstream_etl.profile.report")


def _fmt(v: Any) -> str:
    if v is None:
        return ""
    return str(v)


def write_outputs(result: dict[str, Any], out_dir: Path | str, *, dump_events: bool = False,
                  check_sources: bool = False) -> dict[str, str]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    report = result["report"]
    snap = report["snapshot_date"]
    paths: dict[str, str] = {}

    json_path = out / f"supplier_profile_{snap}.json"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    paths["json"] = str(json_path)

    suppliers = report.get("suppliers") or []
    dim_codes = [d["code"] for d in suppliers[0]["dims"]] if suppliers else []
    ind_keys: list[str] = []
    if suppliers:
        for dim in suppliers[0]["dims"]:
            for ind in dim["indicators"]:
                ind_keys.append(ind["key"])

    # 汇总 CSV（宽表：总分/等级/维度分/指标值）
    summary_path = out / f"supplier_profile_summary_{snap}.csv"
    header = ["supplier_code", "supplier_name", "total_score", "grade", "grade_label", "risk_level", "veto_flag", "missing_dims"]
    header += [f"dim_{c}_score" for c in dim_codes]
    header += [f"ind_{k}" for k in ind_keys]
    with summary_path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        for s in suppliers:
            row = [
                s["supplier_code"], s.get("supplier_name") or "", s["total_score"],
                s["grade"], s["grade_label"], s["risk_level"], s["veto_flag"],
                ";".join(s.get("missing_dims") or []),
            ]
            row += [d["score"] for d in s["dims"]]
            row += [s["metrics"].get(k) for k in ind_keys]
            w.writerow([_fmt(v) for v in row])
    paths["summary_csv"] = str(summary_path)

    # 指标长表 CSV
    long_path = out / f"supplier_profile_indicators_{snap}.csv"
    with long_path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["supplier_code", "supplier_name", "dim_code", "dim_name", "dim_weight", "dim_score",
                    "indicator_key", "indicator_name", "unit", "value", "score", "weight", "missing"])
        for s in suppliers:
            for dim in s["dims"]:
                for ind in dim["indicators"]:
                    w.writerow([
                        s["supplier_code"], s.get("supplier_name") or "",
                        dim["code"], dim["name"], dim["weight"], dim["score"],
                        ind["key"], ind["name"], ind.get("unit") or "",
                        _fmt(ind["value"]), _fmt(ind["score"]), ind["weight"],
                        1 if ind["value"] is None else 0,
                    ])
    paths["indicators_csv"] = str(long_path)

    if dump_events:
        events = result.get("events") or {}
        for name, rows in events.items():
            p = out / f"{name}_{snap}.csv"
            if rows:
                cols = list(rows[0].keys())
                with p.open("w", encoding="utf-8-sig", newline="") as fh:
                    w = csv.DictWriter(fh, fieldnames=cols)
                    w.writeheader()
                    for r in rows:
                        w.writerow({k: _fmt(r.get(k)) for k in cols})
            else:
                p.write_text("", encoding="utf-8")
            paths[name] = str(p)

    if check_sources:
        p = out / f"supplier_profile_sources_{snap}.json"
        p.write_text(json.dumps({
            "snapshot_date": snap, "window": report["window"],
            "source_counts": report["source_counts"], "diagnostics": report["diagnostics"],
            "warnings": report["warnings"],
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        paths["sources"] = str(p)

    logger.info("[画像输出] %s", paths)
    return paths
