# -*- coding: utf-8 -*-
"""
质量规格限种子数据
====================
为两条产线的关键工艺参数预置规格限（USL/LSL/目标值），供
SPC 控制限 / CPK / CMK 计算使用。数据基于实际拓扑 key_fields 设计：

  seat_line（座椅焊装线）:
    FS02/FS05/FS07  焊接电流 A（250~310A，目标 280A）、焊接电压 V（22~26V，目标 24V）、
                    保护气流量 L/min（15~21，目标 18）
    FS06            压装压力 kN、压装位移 mm、调角器扭矩 N·m（38~51，目标 45）
    FS08            螺丝扭矩 N·m（7~10，目标 8.5）
    FS09            最大偏差 mm（单侧，上限 0.2mm）

  seat_rail（第二排座椅骨架装配线）:
    ST00            导轨长度 mm（519~521，目标 520）、导轨直线度 mm/m（单侧 ≤0.5）
    ST10            螺栓扭矩 N·m（25~31，目标 28）、压装力 kN（16~20）、座盆间隙 mm（单侧 ≤1.0）
    ST20            焊接电流 A（270~300A，目标 285A）、焊接电压 V（22~26V，目标 24V）、
                    铆接压力 kN、骨架对齐度 mm（单侧 ≤0.8）
    ST30            拧紧角度 °（77~103，目标 90）
    ST40            插接件插拔力 N（20~30，目标 25）
    ST50            推力 N（40~80N，目标 60N）、滑轨阻力 N、回程力 N、最大推力 N、
                    行程 mm（480±4）、摩擦系数
    ST60            最大位移 mm（单侧 ≤40）、永久变形 mm（单侧 ≤7）
    ST70            最大位移 mm（单侧 ≤40）、永久变形 mm（单侧 ≤8.5）、调角器扭矩 N·m（44~56）
    ST80            质量评分（单侧 ≥85）

调用方式（幂等，已存在则不重复插入）:
    python -m quality_control.seed_specs                       # 插入全部
    python -m quality_control.seed_specs seat_rail_line_data   # 仅指定产线（必须用完整 bucket 名）
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any, Dict, List

logger = logging.getLogger("deepagent_plc.quality_seed")

_PROJECT_ROOT = Path(__file__).resolve().parent.parent

from quality_control import quality_repo  # noqa: E402
from db_schema import get_line_bucket  # noqa: E402

# bucket 来自 schema 真相源（修改产线 bucket → 改 schema JSON，不改这里）
BL_SEAT = get_line_bucket("seat_line")
BL_RAIL = get_line_bucket("seat_rail")

# ── 种子规格定义 ──
SEED_SPECS: List[Dict[str, Any]] = [
    # ── seat_line 焊接工位 ──
    {
        "device_id": "FS02", "metric_field": "weld_current_a",
        "metric_label": "焊接电流", "bucket": BL_SEAT,
        "usl": 310.0, "lsl": 250.0, "target_value": 280.0, "unit": "A",
        "source_type": "historical_derived", "remark": "FS02 焊接电流规格（历史均值 280±15A）",
    },
    {
        "device_id": "FS02", "metric_field": "weld_voltage_v",
        "metric_label": "焊接电压", "bucket": BL_SEAT,
        "usl": 26.0, "lsl": 22.0, "target_value": 24.0, "unit": "V",
        "source_type": "historical_derived", "remark": "FS02 焊接电压规格",
    },
    {
        "device_id": "FS05", "metric_field": "weld_current_a",
        "metric_label": "焊接电流", "bucket": BL_SEAT,
        "usl": 310.0, "lsl": 250.0, "target_value": 280.0, "unit": "A",
        "source_type": "historical_derived", "remark": "FS05 焊接电流规格",
    },
    {
        "device_id": "FS05", "metric_field": "weld_voltage_v",
        "metric_label": "焊接电压", "bucket": BL_SEAT,
        "usl": 26.0, "lsl": 22.0, "target_value": 24.0, "unit": "V",
        "source_type": "historical_derived", "remark": "FS05 焊接电压规格",
    },
    {
        "device_id": "FS07", "metric_field": "weld_current_a",
        "metric_label": "焊接电流", "bucket": BL_SEAT,
        "usl": 310.0, "lsl": 250.0, "target_value": 280.0, "unit": "A",
        "source_type": "historical_derived", "remark": "FS07 补焊工位焊接电流规格",
    },
    {
        "device_id": "FS07", "metric_field": "weld_voltage_v",
        "metric_label": "焊接电压", "bucket": BL_SEAT,
        "usl": 26.0, "lsl": 22.0, "target_value": 24.0, "unit": "V",
        "source_type": "historical_derived", "remark": "FS07 补焊工位焊接电压规格",
    },
    # ── seat_line 焊接保护气 ──
    {
        "device_id": "FS02", "metric_field": "shield_gas_flow_l_min",
        "metric_label": "保护气流量", "bucket": BL_SEAT,
        "usl": 21.0, "lsl": 15.0, "target_value": 18.0, "unit": "L/min",
        "source_type": "historical_derived", "remark": "FS02 焊接保护气流量规格（实测 15~21L/min）",
    },
    {
        "device_id": "FS05", "metric_field": "shield_gas_flow_l_min",
        "metric_label": "保护气流量", "bucket": BL_SEAT,
        "usl": 21.0, "lsl": 15.0, "target_value": 18.0, "unit": "L/min",
        "source_type": "historical_derived", "remark": "FS05 焊接保护气流量规格（实测 15~21L/min）",
    },
    {
        "device_id": "FS07", "metric_field": "shield_gas_flow_l_min",
        "metric_label": "保护气流量", "bucket": BL_SEAT,
        "usl": 21.0, "lsl": 15.0, "target_value": 18.0, "unit": "L/min",
        "source_type": "historical_derived", "remark": "FS07 补焊工位保护气流量规格（实测 15~21L/min）",
    },
    # ── seat_line 紧固工位 ──
    {
        "device_id": "FS08", "metric_field": "screw_torque_nm",
        "metric_label": "螺丝扭矩", "bucket": BL_SEAT,
        "usl": 10.0, "lsl": 7.0, "target_value": 8.5, "unit": "N·m",
        "source_type": "historical_derived", "remark": "FS08 螺丝扭矩规格（实测 7.1~9.9N·m，均值 8.5N·m）",
    },
    # ── seat_line 压装工位 ──
    {
        "device_id": "FS06", "metric_field": "press_force_kn",
        "metric_label": "压装压力", "bucket": BL_SEAT,
        "usl": 25.0, "lsl": 15.0, "target_value": 20.0, "unit": "kN",
        "source_type": "historical_derived", "remark": "FS06 压装压力规格（目标 20kN）",
    },
    {
        "device_id": "FS06", "metric_field": "press_displacement_mm",
        "metric_label": "压装位移", "bucket": BL_SEAT,
        "usl": 5.0, "lsl": 2.0, "target_value": 3.5, "unit": "mm",
        "source_type": "historical_derived", "remark": "FS06 压装位移规格",
    },
    {
        "device_id": "FS06", "metric_field": "recliner_torque_nm",
        "metric_label": "调角器扭矩", "bucket": BL_SEAT,
        "usl": 51.0, "lsl": 38.0, "target_value": 45.0, "unit": "N·m",
        "source_type": "historical_derived", "remark": "FS06 调角器扭矩规格（实测 38.2~50.8N·m，均值 45.0N·m）",
    },
    # ── seat_line 激光测量工位 ──
    {
        "device_id": "FS09", "metric_field": "max_deviation_mm",
        "metric_label": "最大偏差", "bucket": BL_SEAT,
        "usl": 0.2, "lsl": None, "target_value": 0.0, "unit": "mm",
        "source_type": "historical_derived", "remark": "FS09 轮廓测量最大偏差（单侧上限 0.2mm）",
    },
    # ── seat_rail 导轨来料检测工位 ──
    {
        "device_id": "ST00", "metric_field": "rail_length_mm",
        "metric_label": "导轨长度", "bucket": BL_RAIL,
        "usl": 521.0, "lsl": 519.0, "target_value": 520.0, "unit": "mm",
        "source_type": "historical_derived", "remark": "ST00 导轨长度规格（520±1mm，实测 519.6~520.7mm）",
    },
    {
        "device_id": "ST00", "metric_field": "rail_straightness_mm_m",
        "metric_label": "导轨直线度", "bucket": BL_RAIL,
        "usl": 0.5, "lsl": None, "target_value": 0.3, "unit": "mm/m",
        "source_type": "historical_derived", "remark": "ST00 导轨直线度规格（单侧上限 0.5mm/m，实测 0.147~0.453）",
    },
    # ── seat_rail 焊接工位 ──
    {
        "device_id": "ST20", "metric_field": "weld_current_a",
        "metric_label": "焊接电流", "bucket": BL_RAIL,
        "usl": 300.0, "lsl": 270.0, "target_value": 285.0, "unit": "A",
        "source_type": "historical_derived", "remark": "ST20 焊接电流规格（目标 285A）",
    },
    {
        "device_id": "ST20", "metric_field": "weld_voltage_v",
        "metric_label": "焊接电压", "bucket": BL_RAIL,
        "usl": 26.0, "lsl": 22.0, "target_value": 24.0, "unit": "V",
        "source_type": "historical_derived", "remark": "ST20 焊接电压规格（参考 seat 线 FS02 22~26V，实测 22.6~24.1V）",
    },
    {
        "device_id": "ST20", "metric_field": "rivet_force_kn",
        "metric_label": "铆接压力", "bucket": BL_RAIL,
        "usl": 40.0, "lsl": 28.0, "target_value": 34.0, "unit": "kN",
        "source_type": "historical_derived", "remark": "ST20 铆接压力规格",
    },
    {
        "device_id": "ST20", "metric_field": "frame_alignment_mm",
        "metric_label": "骨架对齐度", "bucket": BL_RAIL,
        "usl": 0.8, "lsl": None, "target_value": 0.4, "unit": "mm",
        "source_type": "historical_derived", "remark": "ST20 骨架对齐度规格（单侧上限 0.8mm，实测 0.16~0.73mm）",
    },
    # ── seat_rail 拧紧工位 ──
    {
        "device_id": "ST10", "metric_field": "bolt_torque_nm",
        "metric_label": "螺栓扭矩", "bucket": BL_RAIL,
        "usl": 31.0, "lsl": 25.0, "target_value": 28.0, "unit": "N·m",
        "source_type": "historical_derived", "remark": "ST10 螺栓扭矩规格（基于 30 天实测 24.7~30.9 N·m，均值 27.95）",
    },
    {
        "device_id": "ST10", "metric_field": "press_force_kn",
        "metric_label": "压装力", "bucket": BL_RAIL,
        "usl": 20.0, "lsl": 16.0, "target_value": 18.0, "unit": "kN",
        "source_type": "historical_derived", "remark": "ST10 压装力规格（实测 15.5~21.0kN，均值 18.0kN）",
    },
    {
        "device_id": "ST10", "metric_field": "seat_pan_gap_mm",
        "metric_label": "座盆间隙", "bucket": BL_RAIL,
        "usl": 1.0, "lsl": None, "target_value": 0.5, "unit": "mm",
        "source_type": "historical_derived", "remark": "ST10 座盆间隙规格（单侧上限 1.0mm，实测 0.02~0.95mm）",
    },
    {
        "device_id": "ST30", "metric_field": "tighten_angle_deg",
        "metric_label": "拧紧角度", "bucket": BL_RAIL,
        "usl": 103.0, "lsl": 77.0, "target_value": 90.0, "unit": "°",
        "source_type": "historical_derived", "remark": "ST30 拧紧角度规格（基于 30 天实测 76.8~102.6°，均值 89.95）",
    },
    # ── seat_rail 插接工位 ──
    {
        "device_id": "ST40", "metric_field": "connector_insert_force_n",
        "metric_label": "插接件插拔力", "bucket": BL_RAIL,
        "usl": 30.0, "lsl": 20.0, "target_value": 25.0, "unit": "N",
        "source_type": "historical_derived", "remark": "ST40 插接件插拔力规格（实测 19.0~31.2N，均值 24.9N）",
    },
    # ── seat_rail 性能检测工位 ──
    {
        "device_id": "ST50", "metric_field": "push_force_n",
        "metric_label": "滑轨推力", "bucket": BL_RAIL,
        "usl": 80.0, "lsl": 40.0, "target_value": 60.0, "unit": "N",
        "source_type": "historical_derived", "remark": "ST50 滑轨推力规格（目标 60N）",
    },
    {
        "device_id": "ST50", "metric_field": "slide_resistance_n",
        "metric_label": "滑轨阻力", "bucket": BL_RAIL,
        "usl": 100.0, "lsl": 40.0, "target_value": 70.0, "unit": "N",
        "source_type": "historical_derived", "remark": "ST50 滑轨阻力规格",
    },
    {
        "device_id": "ST50", "metric_field": "friction_coeff",
        "metric_label": "摩擦系数", "bucket": BL_RAIL,
        "usl": 0.30, "lsl": 0.15, "target_value": 0.22, "unit": "",
        "source_type": "historical_derived", "remark": "ST50 摩擦系数规格",
    },
    {
        "device_id": "ST50", "metric_field": "max_force_n",
        "metric_label": "最大推力", "bucket": BL_RAIL,
        "usl": 90.0, "lsl": 60.0, "target_value": 75.0, "unit": "N",
        "source_type": "historical_derived", "remark": "ST50 最大推力规格（初版，实测 61.7~89.1N，建议按检测标准复核）",
    },
    {
        "device_id": "ST50", "metric_field": "return_force_n",
        "metric_label": "回程力", "bucket": BL_RAIL,
        "usl": 115.0, "lsl": 40.0, "target_value": 56.0, "unit": "N",
        "source_type": "historical_derived", "remark": "ST50 回程力规格（初版，实测 43.9~112.8N，建议按检测标准复核）",
    },
    {
        "device_id": "ST50", "metric_field": "travel_mm",
        "metric_label": "滑轨行程", "bucket": BL_RAIL,
        "usl": 484.0, "lsl": 476.0, "target_value": 480.0, "unit": "mm",
        "source_type": "historical_derived", "remark": "ST50 滑轨行程规格（480±4mm，实测 476.8~483.4mm）",
    },
    # ── seat_rail 强度测试工位 ──
    {
        "device_id": "ST60", "metric_field": "max_displacement_mm",
        "metric_label": "最大位移", "bucket": BL_RAIL,
        "usl": 40.0, "lsl": None, "target_value": 18.0, "unit": "mm",
        "source_type": "historical_derived", "remark": "ST60 强度测试最大位移规格（单侧上限 40mm，实测 13.4~37.6mm）",
    },
    {
        "device_id": "ST60", "metric_field": "permanent_deformation_mm",
        "metric_label": "永久变形", "bucket": BL_RAIL,
        "usl": 7.0, "lsl": None, "target_value": 2.0, "unit": "mm",
        "source_type": "historical_derived", "remark": "ST60 强度测试永久变形规格（单侧上限 7mm，实测 0.7~6.84mm）",
    },
    {
        "device_id": "ST70", "metric_field": "max_displacement_mm",
        "metric_label": "最大位移", "bucket": BL_RAIL,
        "usl": 40.0, "lsl": None, "target_value": 22.0, "unit": "mm",
        "source_type": "historical_derived", "remark": "ST70 强度测试最大位移规格（单侧上限 40mm，实测 16.1~40.0mm）",
    },
    {
        "device_id": "ST70", "metric_field": "permanent_deformation_mm",
        "metric_label": "永久变形", "bucket": BL_RAIL,
        "usl": 8.5, "lsl": None, "target_value": 2.5, "unit": "mm",
        "source_type": "historical_derived", "remark": "ST70 强度测试永久变形规格（单侧上限 8.5mm，实测 1.11~8.42mm）",
    },
    {
        "device_id": "ST70", "metric_field": "recliner_torque_nm",
        "metric_label": "调角器扭矩", "bucket": BL_RAIL,
        "usl": 56.0, "lsl": 44.0, "target_value": 50.0, "unit": "N·m",
        "source_type": "historical_derived", "remark": "ST70 调角器扭矩规格（实测 43.8~56.3N·m，均值 50.0N·m）",
    },
    # ── seat_rail 终检工位 ──
    {
        "device_id": "ST80", "metric_field": "quality_score",
        "metric_label": "质量评分", "bucket": BL_RAIL,
        "usl": None, "lsl": 85.0, "target_value": 95.0, "unit": "分",
        "source_type": "historical_derived", "remark": "ST80 终检质量评分规格（单侧下限 85 分，实测 59.1~105.1，均值 94.6）",
    },
]


def seed_quality_specs(bucket: str | None = None, created_by: int = 0) -> Dict[str, Any]:
    """幂等插入种子规格限配置。

    Args:
        bucket: 仅插入指定 bucket（None=全部）
        created_by: 创建人

    Returns:
        {"total": 预置数, "inserted": 新插入数, "skipped": 已存在数, "errors": [...]}
    """
    inserted = skipped = 0
    errors: List[Dict[str, str]] = []

    for spec in SEED_SPECS:
        if bucket and spec["bucket"] != bucket:
            continue
        row = quality_repo.create_specification({
            "tenant_id": 1,
            "device_id": spec["device_id"],
            "metric_field": spec["metric_field"],
            "metric_label": spec["metric_label"],
            "bucket": spec["bucket"],
            "usl": spec["usl"],
            "lsl": spec["lsl"],
            "target_value": spec["target_value"],
            "unit": spec["unit"],
            "source_type": spec["source_type"],
            "requires_review": 0,
            "enabled": 1,
            "remark": spec["remark"],
            "created_by": created_by,
        })
        if row.get("success"):
            inserted += 1
            logger.info("已插入规格 | %s.%s bucket=%s", spec["device_id"], spec["metric_field"], spec["bucket"])
        else:
            skipped += 1  # 唯一键冲突 → 已存在，跳过
    logger.info(
        "规格种子数据初始化完成 | total=%d inserted=%d skipped=%d errors=%d",
        len(SEED_SPECS), inserted, skipped, len(errors),
    )
    return {"total": len(SEED_SPECS), "inserted": inserted, "skipped": skipped, "errors": errors}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    b = sys.argv[1] if len(sys.argv) > 1 else None
    result = seed_quality_specs(bucket=b)
    print(f"种子数据初始化完成: {result}")
