#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""PF-01 离线 replay：对比“旧口径”与“生产掩码口径”的日健康告警候选。

用途：在上线 enforce 前固定 golden set，离线回放历史日期，验证：
* 人工标注为“非生产误报”的告警是否被掩码消除；
* 人工标注为“真实故障”的告警是否仍然保留（零漏报）；
* 逐日输出 maskReason / 非生产设备 / 新增与抑制的告警候选。

Golden set JSON 格式（``--golden``，默认 ``conf/nonprod_golden_set.json``）::

    {
      "windows": [
        {"date": "2026-08-13", "equipment": "SPMT02/.../EAU102FAN061_MA1",
         "expected": "non_production"},
        {"date": "2026-08-13", "equipment": "OTHER/.../DEV",
         "expected": "true_fault"}
      ]
    }

用法::

    # 只回放最近几天（真实 TDengine/MySQL；耗时取决于设备数/天数）
    python tools/replay_nonprod_mask.py --start 2026-08-13 --end 2026-08-14

    # 输出文件 + golden set 校验
    python tools/replay_nonprod_mask.py --start 2026-08-13 --end 2026-08-14 \\
        --golden conf/nonprod_golden_set.json --out out/nonprod_replay.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services import health_daily_etl as E  # noqa: E402
from services import production_mask as pm  # noqa: E402

DEFAULT_GOLDEN = ROOT / "conf" / "nonprod_golden_set.json"


def _dates(start: str, end: str) -> list[str]:
    try:
        s = date.fromisoformat(str(start)[:10])
        e = date.fromisoformat(str(end)[:10])
    except ValueError as exc:
        raise SystemExit(f"日期非法：{start!r} ~ {end!r}（应为 YYYY-MM-DD）") from exc
    if e < s:
        raise SystemExit("--end 不能早于 --start")
    out = []
    cur = s
    while cur <= e:
        out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def _alarm_candidates(rows: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """单日设备行 → 旧扫描器会生成的告警候选（exceeded 或 score < warn_below=80）。"""
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        uid = str(row.get("equipment_id") or "").strip()
        if not uid:
            continue
        score = row.get("health_score")
        try:
            score_f = float(score) if score is not None else 100.0
        except (TypeError, ValueError):
            score_f = 100.0
        exceeded = str(row.get("failure_window") or "") != "暂不预警"
        if exceeded or score_f < 80:
            out[uid] = {
                "score": round(score_f, 1),
                "exceeded": exceeded,
                "current": row.get("current_value"),
                "threshold": row.get("threshold_value"),
                "maskMeta": row.get("mask_meta") or {},
            }
    return out


def compare_day(
    legacy_rows: Sequence[Mapping[str, Any]],
    masked_rows: Sequence[Mapping[str, Any]],
    *,
    labels: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """纯函数：单日对比，供单测与 replay 共用。"""
    legacy = _alarm_candidates(legacy_rows)
    masked = _alarm_candidates(masked_rows)
    suppressed = sorted(set(legacy) - set(masked))
    added = sorted(set(masked) - set(legacy))
    kept = sorted(set(legacy) & set(masked))
    label_map: dict[str, str] = {}
    for item in labels or []:
        uid = str(item.get("equipment") or "").strip()
        exp = str(item.get("expected") or "").strip()
        if uid and exp:
            label_map[uid] = exp
    nonprod_labels = [u for u, e in label_map.items() if e == "non_production"]
    fault_labels = [u for u, e in label_map.items() if e == "true_fault"]
    suppressed_set = set(suppressed)
    masked_set = set(masked)
    return {
        "legacyAlarmCount": len(legacy),
        "maskedAlarmCount": len(masked),
        "suppressed": suppressed,
        "added": added,
        "kept": kept,
        "suppressedNonProduction": [u for u in nonprod_labels if u in suppressed_set],
        "suppressedTrueFault": [u for u in fault_labels if u in suppressed_set],
        "missingTrueFault": [u for u in fault_labels if u not in masked_set],
        "labeledNonProduction": nonprod_labels,
        "labeledTrueFault": fault_labels,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PF-01 非生产掩码离线 replay")
    parser.add_argument("--start", required=True, help="起始日期 YYYY-MM-DD")
    parser.add_argument("--end", required=True, help="结束日期 YYYY-MM-DD")
    parser.add_argument("--golden", default=str(DEFAULT_GOLDEN), help="人工标注 golden set JSON")
    parser.add_argument("--out", default="", help="JSON 报告输出路径")
    parser.add_argument("--trend-days", type=int, default=7)
    parser.add_argument("--max-days", type=int, default=31)
    args = parser.parse_args(argv)

    dates = _dates(args.start, args.end)
    if len(dates) > max(1, int(args.max_days)):
        raise SystemExit(f"回放天数 {len(dates)} 超过 --max-days={args.max_days}")

    label_rows: list[Mapping[str, Any]] = []
    golden_path = Path(args.golden).expanduser() if args.golden else None
    if golden_path and golden_path.is_file():
        try:
            doc = json.loads(golden_path.read_text(encoding="utf-8"))
            label_rows = list(doc.get("windows") or [])
        except Exception as exc:  # noqa: BLE001
            raise SystemExit(f"golden set 读取失败：{exc}") from exc

    labels_by_day: dict[str, list[Mapping[str, Any]]] = {}
    for item in label_rows:
        day = str(item.get("date") or "")[:10]
        if day:
            labels_by_day.setdefault(day, []).append(item)

    report: dict[str, Any] = {"start": dates[0], "end": dates[-1], "days": [], "summary": {}}
    total_legacy = total_masked = total_suppressed = 0
    total_labeled_nonprod = total_labeled_suppressed = total_true_fault_missing = 0
    suppressed_true_faults: list[dict[str, str]] = []

    for day in dates:
        pm.clear_cache()
        masked_res = E.plan({
            "target_date": day, "nonprod_mask": True, "trend_days": args.trend_days,
        })
        legacy_res = E.plan({
            "target_date": day, "nonprod_mask": False, "trend_days": args.trend_days,
            "idle_metrics": ["TMP", "BRG"],
        })
        diff = compare_day(
            legacy_res.get("rows") or [], masked_res.get("rows") or [],
            labels=labels_by_day.get(day, []),
        )
        day_row = {
            "date": day,
            "legacyAlarmCount": diff["legacyAlarmCount"],
            "maskedAlarmCount": diff["maskedAlarmCount"],
            "nonProductionCount": int(masked_res.get("nonProductionCount") or 0),
            "wouldExcludeCount": int(masked_res.get("wouldExcludeCount") or 0),
            "skipReasonCounts": masked_res.get("skipReasonCounts") or {},
            "suppressed": diff["suppressed"],
            "added": diff["added"],
            "labeledNonProduction": diff["labeledNonProduction"],
            "suppressedNonProduction": diff["suppressedNonProduction"],
            "labeledTrueFault": diff["labeledTrueFault"],
            "suppressedTrueFault": diff["suppressedTrueFault"],
            "missingTrueFault": diff["missingTrueFault"],
        }
        report["days"].append(day_row)
        total_legacy += diff["legacyAlarmCount"]
        total_masked += diff["maskedAlarmCount"]
        total_suppressed += len(diff["suppressed"])
        total_labeled_nonprod += len(diff["labeledNonProduction"])
        total_labeled_suppressed += len(diff["suppressedNonProduction"])
        total_true_fault_missing += len(diff["missingTrueFault"])
        for uid in diff["suppressedTrueFault"]:
            suppressed_true_faults.append({"date": day, "equipment": uid})
            total_true_fault_missing += 1
        print(
            f"{day}: legacy={diff['legacyAlarmCount']} masked={diff['maskedAlarmCount']} "
            f"nonprodDevices={day_row['nonProductionCount']} suppressed={len(diff['suppressed'])} "
            f"added={len(diff['added'])}"
        )

    reduction = (
        round(total_labeled_suppressed / total_labeled_nonprod, 4)
        if total_labeled_nonprod else None
    )
    report["summary"] = {
        "legacyAlarmTotal": total_legacy,
        "maskedAlarmTotal": total_masked,
        "suppressedTotal": total_suppressed,
        "labeledNonProductionTotal": total_labeled_nonprod,
        "labeledNonProductionSuppressed": total_labeled_suppressed,
        "labeledNonProductionReduction": reduction,
        "trueFaultMissing": total_true_fault_missing,
        "suppressedTrueFaults": suppressed_true_faults,
        "passed": (
            total_true_fault_missing == 0
            and (total_labeled_nonprod == 0 or (reduction or 0) >= 0.8)
        ),
    }
    print("\nSUMMARY " + json.dumps(report["summary"], ensure_ascii=False))
    if args.out:
        out_path = Path(args.out).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"报告已写入：{out_path.resolve()}")
    return 0 if report["summary"]["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
