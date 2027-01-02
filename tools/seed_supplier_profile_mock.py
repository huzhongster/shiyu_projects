#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""向 jac_paint_agent.jac_supplier_profile_snapshot 写入一批可重复的 mock 画像数据。

用于演示/联调「供应商质量画像与风险预警 → 全量供应商画像」：
- 覆盖 A/B/C/D/E 评级与高/中/低风险、缺失维度、部分缺失指标；
- 含保隆（HW0005）与多家模拟供应商，支持按公司名/编码搜索与分页；
- 用 upstream_etl/profile 的评分内核与五维合并逻辑生成，分数/贡献/等级/风险保持自洽；
- 按 (snapshot_date, supplier_code) upsert，可重复执行。

用法::

    python tools/seed_supplier_profile_mock.py --dry-run
    python tools/seed_supplier_profile_mock.py
    python tools/seed_supplier_profile_mock.py --snapshot 2026-12-28 --env test
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
ETL_ROOT = ROOT / "upstream_etl"
for p in (ROOT, ETL_ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from core import config_env  # noqa: E402
from dao import base as dao  # noqa: E402
from profile.config import load_weights  # noqa: E402
from profile.grouping import to_five_dims  # noqa: E402
from profile.scoring import compute_scores  # noqa: E402

TABLE = "jac_supplier_profile_snapshot"

# (code, name, profile_type, extras)
# extras: missing_dims 指定整维缺失；partial 指定个别指标置空
MOCK_SUPPLIERS: list[dict[str, Any]] = [
    {"code": "HW0005", "name": "上海保隆汽车科技（安徽）有限公司", "type": "baolong"},
    {"code": "MOCK-SUP-001", "name": "苏州安驰精密部件有限公司", "type": "excellent"},
    {"code": "MOCK-SUP-002", "name": "宁波瑞泰橡塑科技有限公司", "type": "excellent"},
    {"code": "MOCK-SUP-003", "name": "常州华晟汽车饰件有限公司", "type": "qualified"},
    {"code": "MOCK-SUP-004", "name": "无锡精工密封科技有限公司", "type": "qualified", "partial": ["claim_amount"]},
    {"code": "MOCK-SUP-005", "name": "合肥联创材料科技有限公司", "type": "good"},
    {"code": "MOCK-SUP-006", "name": "芜湖恒信涂装材料有限公司", "type": "average", "missing_dims": ["delivery"]},
    {"code": "MOCK-SUP-007", "name": "南京科锐电子有限公司", "type": "average"},
    {"code": "MOCK-SUP-008", "name": "扬州宏远金属制品有限公司", "type": "average", "partial": ["rw_close_rate"]},
    {"code": "MOCK-SUP-009", "name": "宁波海天精密模具有限公司", "type": "qualified"},
    {"code": "MOCK-SUP-010", "name": "常州新北表面处理有限公司", "type": "poor", "missing_dims": ["process"]},
    {"code": "MOCK-SUP-011", "name": "苏州辰光光电科技有限公司", "type": "poor"},
    {"code": "MOCK-SUP-012", "name": "嘉兴恒达紧固件有限公司", "type": "warning"},
    {"code": "MOCK-SUP-013", "name": "湖州永盛包装材料有限公司", "type": "excellent", "partial": ["chg_material_cnt"]},
    {"code": "MOCK-SUP-014", "name": "南通振华化工有限公司", "type": "poor", "partial": ["claim_cnt"]},
    {"code": "MOCK-SUP-015", "name": "镇江润达汽车零部件有限公司", "type": "qualified"},
    {"code": "MOCK-SUP-016", "name": "杭州临安复合材料有限公司", "type": "average", "missing_dims": ["delivery"]},
    {"code": "MOCK-SUP-017", "name": "绍兴柯桥精密机械有限公司", "type": "critical"},
    {"code": "MOCK-SUP-018", "name": "温州瑞明汽车部件有限公司", "type": "qualified", "partial": ["spc_red"]},
    {"code": "MOCK-SUP-019", "name": "金华宏昌涂装设备有限公司", "type": "warning"},
    {"code": "MOCK-SUP-020", "name": "台州鑫源橡塑有限公司", "type": "poor", "missing_dims": ["change_claim"]},
    {"code": "MOCK-SUP-021", "name": "上海青浦精密弹簧有限公司", "type": "excellent"},
    {"code": "MOCK-SUP-022", "name": "苏州吴中电子材料有限公司", "type": "qualified", "partial": ["cpk_ok_pct"]},
    {"code": "MOCK-SUP-023", "name": "宁波北仑汽车管路有限公司", "type": "average"},
    {"code": "MOCK-SUP-024", "name": "合肥经开汽车配件有限公司", "type": "critical", "missing_dims": ["delivery"]},
    {"code": "MOCK-SUP-025", "name": "常州武进精密五金有限公司", "type": "poor", "missing_dims": ["process"]},
    {"code": "MOCK-SUP-026", "name": "无锡惠山汽车内饰有限公司", "type": "qualified"},
    {"code": "MOCK-SUP-027", "name": "苏州工业园区智能装备有限公司", "type": "excellent"},
    {"code": "MOCK-SUP-028", "name": "芜湖鸠江汽车零部件有限公司", "type": "average"},
]

_BASE_METRICS: dict[str, dict[str, float | None]] = {
    "excellent": {
        "iqc_pass_rate": 99.8, "iqc_ppm": 320.0, "iqc_critical_cnt": 0, "iqc_repeat_rate": 1.2,
        "cpk_min": 1.82, "spc_red": 0, "spc_judge": 0, "cpk_ok_pct": 98.0,
        "otd_rate": 99.0, "avg_delay_days": 0.1, "shortage_rate": 0.2,
        "rw_close_rate": 99.0, "rw_overdue": 0, "rw_8d_ontime_rate": 98.0, "rw_recurrence": 0,
        "chg_cnt": 0, "chg_material_cnt": 0, "claim_cnt": 0, "claim_amount": 0.0,
    },
    "good": {
        "iqc_pass_rate": 98.8, "iqc_ppm": 950.0, "iqc_critical_cnt": 0, "iqc_repeat_rate": 3.0,
        "cpk_min": 1.45, "spc_red": 1, "spc_judge": 1, "cpk_ok_pct": 89.0,
        "otd_rate": 96.5, "avg_delay_days": 0.8, "shortage_rate": 0.9,
        "rw_close_rate": 92.0, "rw_overdue": 1, "rw_8d_ontime_rate": 90.0, "rw_recurrence": 1,
        "chg_cnt": 1, "chg_material_cnt": 1, "claim_cnt": 0, "claim_amount": 0.1,
    },
    "average": {
        "iqc_pass_rate": 95.2, "iqc_ppm": 2600.0, "iqc_critical_cnt": 0, "iqc_repeat_rate": 8.0,
        "cpk_min": 1.05, "spc_red": 2, "spc_judge": 4, "cpk_ok_pct": 72.0,
        "otd_rate": 90.0, "avg_delay_days": 2.0, "shortage_rate": 2.5,
        "rw_close_rate": 78.0, "rw_overdue": 2, "rw_8d_ontime_rate": 75.0, "rw_recurrence": 2,
        "chg_cnt": 2, "chg_material_cnt": 2, "claim_cnt": 1, "claim_amount": 0.8,
    },
    "qualified": {
        "iqc_pass_rate": 97.2, "iqc_ppm": 1550.0, "iqc_critical_cnt": 0, "iqc_repeat_rate": 5.0,
        "cpk_min": 1.22, "spc_red": 1, "spc_judge": 2, "cpk_ok_pct": 82.0,
        "otd_rate": 93.5, "avg_delay_days": 1.2, "shortage_rate": 1.5,
        "rw_close_rate": 87.0, "rw_overdue": 1, "rw_8d_ontime_rate": 84.0, "rw_recurrence": 1,
        "chg_cnt": 1, "chg_material_cnt": 1, "claim_cnt": 0, "claim_amount": 0.2,
    },
    "warning": {
        "iqc_pass_rate": 93.2, "iqc_ppm": 3400.0, "iqc_critical_cnt": 0, "iqc_repeat_rate": 11.0,
        "cpk_min": 0.88, "spc_red": 3, "spc_judge": 5, "cpk_ok_pct": 62.0,
        "otd_rate": 86.5, "avg_delay_days": 2.6, "shortage_rate": 3.6,
        "rw_close_rate": 72.0, "rw_overdue": 2, "rw_8d_ontime_rate": 68.0, "rw_recurrence": 2,
        "chg_cnt": 2, "chg_material_cnt": 2, "claim_cnt": 1, "claim_amount": 1.2,
    },
    "poor": {
        "iqc_pass_rate": 89.0, "iqc_ppm": 6200.0, "iqc_critical_cnt": 1, "iqc_repeat_rate": 18.0,
        "cpk_min": 0.62, "spc_red": 5, "spc_judge": 7, "cpk_ok_pct": 42.0,
        "otd_rate": 80.0, "avg_delay_days": 4.0, "shortage_rate": 6.0,
        "rw_close_rate": 58.0, "rw_overdue": 5, "rw_8d_ontime_rate": 55.0, "rw_recurrence": 4,
        "chg_cnt": 5, "chg_material_cnt": 4, "claim_cnt": 3, "claim_amount": 3.2,
    },
    "critical": {
        "iqc_pass_rate": 82.0, "iqc_ppm": 11500.0, "iqc_critical_cnt": 2, "iqc_repeat_rate": 28.0,
        "cpk_min": 0.42, "spc_red": 8, "spc_judge": 9, "cpk_ok_pct": 25.0,
        "otd_rate": 72.0, "avg_delay_days": 6.0, "shortage_rate": 9.0,
        "rw_close_rate": 45.0, "rw_overdue": 7, "rw_8d_ontime_rate": 40.0, "rw_recurrence": 6,
        "chg_cnt": 7, "chg_material_cnt": 5, "claim_cnt": 5, "claim_amount": 6.5,
    },
    # 保隆参考画像：来料表面合格但过程能力偏弱；交付缺数据，整改偏弱
    "baolong": {
        "iqc_pass_rate": 99.57, "iqc_ppm": 3144.8, "iqc_critical_cnt": 0, "iqc_repeat_rate": 12.0,
        "cpk_min": 0.34, "spc_red": 3, "spc_judge": 8, "cpk_ok_pct": 20.1,
        "otd_rate": None, "avg_delay_days": None, "shortage_rate": None,
        "rw_close_rate": 18.2, "rw_overdue": 4, "rw_8d_ontime_rate": 0.0, "rw_recurrence": 6,
        "chg_cnt": 2, "chg_material_cnt": 1, "claim_cnt": 1, "claim_amount": 0.6,
    },
}

_DIM_METRICS = {
    "incoming": ["iqc_pass_rate", "iqc_ppm", "iqc_critical_cnt", "iqc_repeat_rate"],
    "process": ["cpk_min", "spc_red", "spc_judge", "cpk_ok_pct"],
    "delivery": ["otd_rate", "avg_delay_days", "shortage_rate"],
    "rectify": ["rw_close_rate", "rw_overdue", "rw_8d_ontime_rate", "rw_recurrence"],
    "change": ["chg_cnt", "chg_material_cnt"],
    "claim": ["claim_cnt", "claim_amount"],
}


def _adjust_metrics(item: dict[str, Any], idx: int) -> dict[str, Any]:
    base = dict(_BASE_METRICS[item["type"]])
    if item["type"] == "baolong":
        return base
    # 轻微确定性扰动，让同档供应商分数不完全相同
    delta = ((idx * 37) % 11 - 5) / 100.0
    for key in ("iqc_pass_rate", "cpk_min", "otd_rate", "rw_close_rate"):
        if base.get(key) is not None:
            base[key] = round(float(base[key]) + delta, 2)
    for key in ("avg_delay_days", "shortage_rate", "iqc_ppm", "claim_amount"):
        if base.get(key) is not None and idx % 3 == 0:
            base[key] = round(float(base[key]) * (1 + delta / 2), 2)
    return base


def _apply_missing(metrics: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    out = dict(metrics)
    for dim_code in item.get("missing_dims") or []:
        source_dims = ("change", "claim") if dim_code == "change_claim" else (dim_code,)
        for source in source_dims:
            for key in _DIM_METRICS.get(source, []):
                out[key] = None
    for key in item.get("partial") or []:
        out[key] = None
    return out


def _source_counts(item: dict[str, Any], idx: int) -> dict[str, int]:
    return {
        "inspections": 120 + idx * 13,
        "badness": 3 + idx % 7,
        "process_params": 40 + idx * 5,
        "process_details": 180 + idx * 11,
        "quality_issues": 6 + idx % 9,
        "reject_dispositions": 1 + idx % 5,
        "delivery": 0 if "delivery" in (item.get("missing_dims") or []) else 80 + idx * 3,
    }


def build_rows(snapshot: dt.date) -> list[dict[str, Any]]:
    weights = load_weights()
    end = snapshot
    start = snapshot - dt.timedelta(days=int((weights.get("window") or {}).get("snapshot_days") or 28) - 1)
    computed_at = dt.datetime.combine(snapshot, dt.time(2, 30, 0))
    rows: list[dict[str, Any]] = []
    for idx, item in enumerate(MOCK_SUPPLIERS):
        metrics = _apply_missing(_adjust_metrics(item, idx), item)
        scores = compute_scores(metrics, weights)
        dims = to_five_dims({"dims": scores["dims"]})
        by_code = {d["code"]: d for d in dims}
        missing_dims = [d["code"] for d in dims if d.get("missing")]
        warnings: list[dict[str, str]] = []
        if missing_dims:
            warnings.append({
                "code": "missing_dims",
                "message": f"缺失维度按中性分 80 处理：{','.join(missing_dims)}",
            })
        if item.get("partial"):
            warnings.append({
                "code": "partial_indicators",
                "message": f"部分指标窗口内无数据：{','.join(item['partial'])}",
            })
        rows.append({
            "snapshot_date": end,
            "supplier_code": item["code"],
            "supplier_name": item["name"],
            "total_score": scores["total_score"],
            "grade": scores["grade"],
            "grade_label": scores["grade_label"],
            "risk_level": scores["risk_level"],
            "missing_dims": ",".join(missing_dims),
            "incoming_score": (by_code.get("incoming") or {}).get("score"),
            "process_score": (by_code.get("process") or {}).get("score"),
            "delivery_score": (by_code.get("delivery") or {}).get("score"),
            "rectify_score": (by_code.get("rectify") or {}).get("score"),
            "change_claim_score": (by_code.get("change_claim") or {}).get("score"),
            "dims_json": json.dumps(dims, ensure_ascii=False),
            "metrics_json": json.dumps(metrics, ensure_ascii=False),
            "warnings_json": json.dumps(warnings, ensure_ascii=False),
            "window_start": start,
            "window_end": end,
            "weights_version": str(weights.get("version") or "1.0"),
            "source_counts_json": json.dumps(_source_counts(item, idx), ensure_ascii=False),
            "computed_at": computed_at,
        })
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="向 jac_supplier_profile_snapshot 写入 mock 画像数据")
    parser.add_argument("--snapshot", default=dt.date.today().isoformat(), help="快照日期 YYYY-MM-DD，默认今天")
    parser.add_argument("--env", default=None, help="环境名（默认 test；prod 需配置 GaussDB）")
    parser.add_argument("--dry-run", action="store_true", help="只打印将写入的数据摘要，不写库")
    args = parser.parse_args(argv)

    try:
        snapshot = dt.date.fromisoformat(args.snapshot)
    except ValueError:
        print(f"[错误] --snapshot 格式应为 YYYY-MM-DD：{args.snapshot}", file=sys.stderr)
        return 2

    config_env.bootstrap_environment(args.env)
    rows = build_rows(snapshot)
    by_grade: dict[str, int] = {}
    by_risk: dict[str, int] = {}
    for row in rows:
        by_grade[row["grade"]] = by_grade.get(row["grade"], 0) + 1
        by_risk[row["risk_level"]] = by_risk.get(row["risk_level"], 0) + 1
    print(f"[mock] snapshot={snapshot} suppliers={len(rows)} grades={by_grade} risks={by_risk}")
    for row in rows:
        print(
            f"  {row['supplier_code']:<14} {row['supplier_name']:<24} "
            f"score={row['total_score']:>6} grade={row['grade']} risk={row['risk_level']} "
            f"missing={row['missing_dims'] or '-'}"
        )
    if args.dry_run:
        print("[mock] dry-run：未写入数据库")
        return 0

    # mock 只允许写入 MySQL 演示/联调库；GaussDB 生产画像必须由
    # upstream_etl/profile_compute.py --persist 写入真实计算结果。
    try:
        dialect = str(dao.dialect() or "").lower()
    except Exception as exc:  # noqa: BLE001
        print(f"[错误] 无法识别目标数据库方言：{exc}", file=sys.stderr)
        return 2
    if dialect != "mysql":
        print(
            f"[错误] mock 画像只允许写入 MySQL，当前归档库方言={dialect}。"
            "GaussDB 请执行 upstream_etl/profile_compute.py --persist 生成真实画像，"
            "不要写入 mock 数据。",
            file=sys.stderr,
        )
        return 2

    cols = dao.table_columns(TABLE)
    if not cols:
        print(
            f"[错误] 表 {TABLE} 不存在；请先执行主项目 schema 初始化/迁移（db_schema.init_all_tables）",
            file=sys.stderr,
        )
        return 1

    written = 0
    for row in rows:
        dao.upsert(TABLE, row)
        written += 1
    print(f"[mock] 已 upsert {written} 行到 jac_paint_agent.{TABLE}（snapshot={snapshot}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
