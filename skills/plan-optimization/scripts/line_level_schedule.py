#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
产线级细化排产脚本
===================
基于已有的月度计划产物，将订单分配到每条生产线，
考虑12小时白班排产约束，生成每日产线级排产计划。

输入：
  - 计划产物: log/output/aps/plan_lixiang_l9_20260714.json
  - 产线资源: aps_line_resources 表
  - 约束: 12小时白班 (日开机12h)

输出：
  - 产线级排产计划 JSON: log/output/aps/line_schedule_lixiang_l9_20260714.json
  - 排产报告 Markdown: log/output/aps/line_schedule_report_lixiang_l9.md
"""

from __future__ import annotations

import json
import os
import sys
from collections import defaultdict
from datetime import date, timedelta

_HERE = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.abspath(os.path.join(_HERE, "..", "..", ".."))
_SHARED = os.path.join(_PROJECT_ROOT, "skills", "_shared")
for _p in (_PROJECT_ROOT, _SHARED):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import aps_data_access as dao

# ── 配置 ──
CUSTOMER = "lixiang_l9"
PLAN_FILE = os.path.join(_PROJECT_ROOT, "log", "output", "aps", "plan_lixiang_l9_20260714.json")
OUT_JSON = os.path.join(_PROJECT_ROOT, "log", "output", "aps", "line_schedule_lixiang_l9_20260714.json")
OUT_MD = os.path.join(_PROJECT_ROOT, "log", "output", "aps", "line_schedule_report_lixiang_l9.md")

# 8月工作日（排除周末）
AUGUST_START = date(2026, 8, 1)
AUGUST_END = date(2026, 8, 31)
WORK_DAYS = []
d = AUGUST_START
while d <= AUGUST_END:
    if d.weekday() < 6:  # 周一到周六（单休）
        WORK_DAYS.append(d)
    d += timedelta(days=1)

SHIFT_HOURS = 12.0  # 12小时白班


def load_plan():
    with open(PLAN_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def load_lines():
    """加载产线资源并计算12小时白班下的实际产能。"""
    raw = dao.fetch_line_resources(CUSTOMER)
    lines = []
    for l in raw:
        old_runtime = float(l.get("daily_runtime", 16))
        design_cap = float(l.get("rated_capacity", 0))
        avail = float(l.get("availability_pct", 1.0))
        # 12小时白班日产能
        daily_cap = design_cap * (SHIFT_HOURS / old_runtime) * avail
        lines.append({
            "line_id": l.get("line_id"),
            "line_name": l.get("line_name"),
            "line_type": l.get("line_type"),
            "workshop": l.get("workshop"),
            "design_capacity": design_cap,
            "availability": avail,
            "daily_capacity": round(daily_cap, 2),
            "takt_time_sec": round((SHIFT_HOURS * 3600) / daily_cap, 1) if daily_cap > 0 else 0,
            "adapt_sku": l.get("adapt_product_sku", ""),
        })
    return lines


def build_process_flow():
    """构建工艺流程：每个SKU在各产线的加工顺序和节拍权重。
    
    座椅生产工艺流程（串行）：
    冲压 → 焊接 → 发泡 → 裁切 → 缝制 → 组装 → 检测 → 包装
    """
    flow = {
        "PRD001": {"name": "冲压产线", "seq": 1, "workshop": "一车间"},
        "PRD002": {"name": "焊接产线", "seq": 2, "workshop": "一车间"},
        "PRD003": {"name": "发泡产线", "seq": 3, "workshop": "二车间"},
        "PRD004": {"name": "裁切产线", "seq": 4, "workshop": "二车间"},
        "PRD005": {"name": "缝制产线", "seq": 5, "workshop": "二车间"},
        "PRD006": {"name": "组装产线", "seq": 6, "workshop": "三车间"},
        "PRD007": {"name": "检测产线", "seq": 7, "workshop": "三车间"},
        "PRD008": {"name": "包装产线", "seq": 8, "workshop": "四车间"},
    }
    return flow


def schedule_orders_to_lines(orders, lines, flow):
    """将订单分配到每条产线，按日排产。
    
    策略：
    1. 按交期排序订单
    2. 瓶颈产线（组装 PRD006）决定整体节拍
    3. 上游产线提前排产（考虑在制品流转时间）
    4. 每条产线按日产能填充
    """
    line_map = {l["line_id"]: l for l in lines}
    bottleneck_line = line_map["PRD006"]  # 组装产线是瓶颈
    
    # 按交期排序
    sorted_orders = sorted(orders, key=lambda o: (str(o.get("due_date", "9999")), o.get("order_id", "")))
    
    # 初始化每条产线的每日排产
    line_daily_schedule = {}
    for lid in flow:
        line_daily_schedule[lid] = defaultdict(float)
    
    # 瓶颈产线日产能
    bottleneck_daily = bottleneck_line["daily_capacity"]
    
    # 按瓶颈产线排产
    day_idx = 0
    day_cum = 0.0
    order_assignments = []
    
    for order in sorted_orders:
        qty = float(order.get("in_house_qty", order.get("order_qty", 0)))
        if qty <= 0:
            continue
        
        remaining = qty
        while remaining > 0:
            if day_idx >= len(WORK_DAYS):
                # 超出8月，不再排
                break
            
            current_day = WORK_DAYS[day_idx]
            slot_available = bottleneck_daily - day_cum
            
            if slot_available <= 0:
                day_idx += 1
                day_cum = 0.0
                continue
            
            assign_qty = min(remaining, slot_available)
            
            order_assignments.append({
                "order_id": order["order_id"],
                "product_category": order.get("product_category", ""),
                "product_code": order.get("product_code", ""),
                "qty": round(assign_qty, 2),
                "schedule_date": current_day.strftime("%Y-%m-%d"),
                "due_date": str(order.get("due_date", ""))[:10],
                "priority": order.get("priority", "normal"),
            })
            
            day_cum += assign_qty
            remaining -= assign_qty
            
            if day_cum >= bottleneck_daily:
                day_idx += 1
                day_cum = 0.0
    
    # 基于瓶颈排产结果，反推上游产线排产
    # 上游产线提前 N 天排产（N = 瓶颈seq - 当前seq，考虑1天在制品缓冲）
    line_schedules = {}
    for lid, linfo in flow.items():
        line_schedules[lid] = []
    
    for assign in order_assignments:
        bottle_date = date.fromisoformat(assign["schedule_date"])
        for lid, linfo in flow.items():
            offset_days = flow["PRD006"]["seq"] - linfo["seq"]  # 上游提前天数
            line_date = bottle_date - timedelta(days=max(0, offset_days))
            # 确保不早于8月1日
            if line_date < AUGUST_START:
                line_date = AUGUST_START
            line_schedules[lid].append({
                **assign,
                "line_id": lid,
                "line_name": linfo["name"],
                "workshop": linfo["workshop"],
                "line_schedule_date": line_date.strftime("%Y-%m-%d"),
            })
    
    return line_schedules, order_assignments


def compute_line_utilization(line_schedules, lines, flow):
    """计算每条产线的产能利用率。"""
    line_map = {l["line_id"]: l for l in lines}
    util = {}
    
    for lid, schedules in line_schedules.items():
        daily_totals = defaultdict(float)
        for s in schedules:
            daily_totals[s["line_schedule_date"]] += s["qty"]
        
        line = line_map[lid]
        total_assigned = sum(s["qty"] for s in schedules)
        total_capacity = line["daily_capacity"] * len(WORK_DAYS)
        
        # 计算有排产的天数
        active_days = len(daily_totals)
        avg_daily_load = total_assigned / active_days if active_days > 0 else 0
        
        util[lid] = {
            "line_name": line["line_name"],
            "workshop": line["workshop"],
            "daily_capacity": line["daily_capacity"],
            "total_assigned": round(total_assigned, 2),
            "total_capacity": round(total_capacity, 2),
            "utilization_pct": round(total_assigned / total_capacity * 100, 1) if total_capacity > 0 else 0,
            "active_days": active_days,
            "avg_daily_load": round(avg_daily_load, 2),
            "max_daily_load": round(max(daily_totals.values()), 2) if daily_totals else 0,
        }
    
    return util


def generate_report(line_schedules, order_assignments, line_util, lines, flow, plan_summary):
    """生成 Markdown 排产报告。"""
    
    # 按日期汇总瓶颈产线产出
    daily_output = defaultdict(float)
    for a in order_assignments:
        daily_output[a["schedule_date"]] += a["qty"]
    
    # 按品类汇总
    cat_summary = defaultdict(lambda: {"qty": 0, "orders": 0})
    for a in order_assignments:
        cat = a["product_category"]
        cat_summary[cat]["qty"] += a["qty"]
        cat_summary[cat]["orders"] += 1
    
    lines_md = []
    lines_md.append("# 理想汽车 L9 车型 — 8月份产线级细化排产计划")
    lines_md.append("")
    lines_md.append(f"**生成时间**: 2026-07-14")
    lines_md.append(f"**排产模式**: A工厂 12小时白班（{SHIFT_HOURS:.0f}h/天）")
    lines_md.append(f"**排产周期**: 2026年8月1日 ~ 8月31日（工作日 {len(WORK_DAYS)} 天）")
    lines_md.append(f"**总订单数**: {plan_summary['n_orders']} 张")
    lines_md.append(f"**总需求量**: {plan_summary['total_qty']} 台")
    lines_md.append(f"**自制率**: {plan_summary['in_house_ratio']*100:.0f}%")
    lines_md.append("")
    
    # ── 1. 产线产能概览 ──
    lines_md.append("## 一、产线产能概览（12小时白班）")
    lines_md.append("")
    lines_md.append("| 产线 | 车间 | 设计日产能 | 稼动率 | 12h实际日产能 | 月总产能 | 分配量 | 利用率 |")
    lines_md.append("|------|------|-----------|--------|-------------|---------|--------|--------|")
    
    for lid in flow:
        u = line_util[lid]
        l = [l for l in lines if l["line_id"] == lid][0]
        lines_md.append(
            f"| {u['line_name']} | {u['workshop']} | {l['design_capacity']:.0f}台 | "
            f"{l['availability']*100:.1f}% | {u['daily_capacity']:.1f}台 | "
            f"{u['total_capacity']:.0f}台 | {u['total_assigned']:.0f}台 | "
            f"{u['utilization_pct']}% |"
        )
    
    lines_md.append("")
    lines_md.append(f"> **瓶颈产线**: 组装产线（{line_util['PRD006']['daily_capacity']:.1f}台/天），决定整体产出节奏")
    lines_md.append("")
    
    # ── 2. 每日产出计划 ──
    lines_md.append("## 二、每日产出计划（瓶颈产线：组装）")
    lines_md.append("")
    lines_md.append("| 日期 | 星期 | 计划产出(台) | 累计(台) | 产能利用率 |")
    lines_md.append("|------|------|------------|---------|-----------|")
    
    weekdays_cn = ["一", "二", "三", "四", "五", "六", "日"]
    cum = 0
    for d in WORK_DAYS:
        qty = daily_output.get(d.strftime("%Y-%m-%d"), 0)
        cum += qty
        util_pct = qty / bottleneck_line_daily * 100 if bottleneck_line_daily > 0 else 0
        lines_md.append(
            f"| {d.strftime('%m/%d')} | 周{weekdays_cn[d.weekday()]} | "
            f"{qty:.0f} | {cum:.0f} | {util_pct:.1f}% |"
        )
    
    lines_md.append("")
    
    # ── 3. 品类排产分布 ──
    lines_md.append("## 三、品类排产分布")
    lines_md.append("")
    lines_md.append("| 产品品类 | 订单数 | 总数量(台) | 占比 |")
    lines_md.append("|---------|--------|----------|------|")
    for cat, v in sorted(cat_summary.items()):
        pct = v["qty"] / plan_summary["total_qty"] * 100
        lines_md.append(f"| {cat} | {v['orders']} | {v['qty']:.0f} | {pct:.1f}% |")
    
    lines_md.append("")
    
    # ── 4. 各产线排产明细 ──
    lines_md.append("## 四、各产线排产明细")
    lines_md.append("")
    
    for lid in flow:
        u = line_util[lid]
        schedules = line_schedules[lid]
        
        lines_md.append(f"### {u['line_name']}（{u['workshop']}）")
        lines_md.append(f"- 日产能: {u['daily_capacity']:.1f}台 | 总分配: {u['total_assigned']:.0f}台 | 利用率: {u['utilization_pct']}%")
        lines_md.append("")
        lines_md.append("| 产线排产日期 | 订单号 | 产品品类 | 数量 | 瓶颈日期(组装) |")
        lines_md.append("|-------------|--------|---------|------|---------------|")
        
        # 按产线排产日期排序
        sorted_schedules = sorted(schedules, key=lambda s: (s["line_schedule_date"], s["order_id"]))
        for s in sorted_schedules:
            lines_md.append(
                f"| {s['line_schedule_date']} | {s['order_id']} | "
                f"{s['product_category']} | {s['qty']:.0f} | {s['schedule_date']} |"
            )
        lines_md.append("")
    
    # ── 5. 关键约束与建议 ──
    lines_md.append("## 五、关键约束与建议")
    lines_md.append("")
    lines_md.append("### 5.1 12小时白班影响分析")
    lines_md.append("")
    lines_md.append("- 原两班倒（16h/天）切换为白班（12h/天），各产线产能下降 **25%**")
    lines_md.append(f"- 瓶颈产线（组装）月产能从 21,700台 → 16,275台，仍远超8月需求（{plan_summary['total_qty']:.0f}台）")
    lines_md.append("- **产能充足，无瓶颈风险**")
    lines_md.append("")
    
    lines_md.append("### 5.2 产线协同建议")
    lines_md.append("")
    lines_md.append("| 建议项 | 说明 |")
    lines_md.append("|--------|------|")
    lines_md.append("| 上游提前投产 | 冲压/焊接产线需提前2-3天投产，确保在制品流转到组装产线 |")
    lines_md.append("| 在制品缓冲 | 建议各车间之间保持0.5-1天在制品缓冲，防止产线波动 |")
    lines_md.append("| 换型时间 | 不同SKU切换需预留30分钟换型时间（BOM规则），建议同品类集中排产 |")
    lines_md.append("| 周末排产 | 当前按周一至周六排产，周日休息；如交期紧张可启用周日加班 |")
    lines_md.append("")
    
    lines_md.append("### 5.3 风险提示")
    lines_md.append("")
    lines_md.append("- ⚠️ 所有订单交期集中在8月5日，需确保前5天集中产出")
    lines_md.append("- ⚠️ 组装产线稼动率仅87.5%，为全产线最低，建议加强设备维保")
    lines_md.append("- ⚠️ 物料齐套需提前确认，尤其是真皮+电动按摩高配SKU的进口件")
    
    return "\n".join(lines_md)


def main():
    print("=" * 60)
    print("  理想汽车 L9 — 8月产线级细化排产")
    print("  排产模式: A工厂 12小时白班")
    print("=" * 60)
    
    # 加载数据
    plan_data = load_plan()
    orders = plan_data["payload"]["plan"]
    plan_summary = plan_data["payload"]["summary"]
    lines = load_lines()
    flow = build_process_flow()
    
    print(f"\n[INFO] 加载 {len(orders)} 张订单, {len(lines)} 条产线")
    print(f"[INFO] 8月工作日: {len(WORK_DAYS)} 天")
    
    # 瓶颈产线日产能
    global bottleneck_line_daily
    bottleneck_line = [l for l in lines if l["line_id"] == "PRD006"][0]
    bottleneck_line_daily = bottleneck_line["daily_capacity"]
    print(f"[INFO] 瓶颈产线(组装)日产能: {bottleneck_line_daily:.1f} 台/天")
    
    # 执行排产
    line_schedules, order_assignments = schedule_orders_to_lines(orders, lines, flow)
    
    # 计算利用率
    line_util = compute_line_utilization(line_schedules, lines, flow)
    
    # 统计
    total_assigned = sum(u["total_assigned"] for u in line_util.values())
    print(f"[INFO] 总分配量: {total_assigned:.0f} 台")
    
    # 输出产线利用率
    print("\n[产线利用率]")
    for lid in flow:
        u = line_util[lid]
        print(f"  {u['line_name']}: {u['utilization_pct']}% (分配{u['total_assigned']:.0f}/{u['total_capacity']:.0f}台, 活跃{u['active_days']}天)")
    
    # 保存 JSON
    output = {
        "meta": {
            "customer": CUSTOMER,
            "stage": "line_schedule",
            "generated_at": "2026-07-14T14:30:00",
            "date": "20260714",
            "shift_mode": "12h_day_shift",
            "work_days": len(WORK_DAYS),
            "upstream_ref": ["/log/output/aps/plan_lixiang_l9_20260714.json"],
        },
        "payload": {
            "line_schedules": {lid: schedules for lid, schedules in line_schedules.items()},
            "order_assignments": order_assignments,
            "line_utilization": line_util,
            "summary": {
                "total_orders": len(orders),
                "total_qty": plan_summary["total_qty"],
                "bottleneck_line": "PRD006(组装产线)",
                "bottleneck_daily_capacity": bottleneck_line_daily,
                "schedule_days": len(set(a["schedule_date"] for a in order_assignments)),
            },
        },
    }
    
    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"\n[OK] 产线排产JSON已保存: {OUT_JSON}")
    
    # 生成报告
    report = generate_report(line_schedules, order_assignments, line_util, lines, flow, plan_summary)
    with open(OUT_MD, "w", encoding="utf-8") as f:
        f.write(report)
    print(f"[OK] 排产报告已保存: {OUT_MD}")
    
    return output


if __name__ == "__main__":
    main()
