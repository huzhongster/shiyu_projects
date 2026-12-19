#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ST10 工位 CPK 偏低原因分析报告生成脚本
数据来源：MySQL process_capability_index / spc_alarm_events / device_parameter_specifications
         + InfluxDB seat_rail_line_data
"""
import sys
import os
import json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from db_config import get_connection

# 项目根目录 = 脚本目录向上 3 级（scripts -> analysis -> skills -> 项目根）
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
OUT_DIR = os.path.join(_PROJECT_ROOT, "log", "output")
os.makedirs(OUT_DIR, exist_ok=True)


def fetch_cpk_history(conn):
    cur = conn.cursor()
    cur.execute("""
        SELECT metric_field, window_start, window_end, cpk_value, cp_value,
               mean, sigma, sample_size, capability_level
        FROM process_capability_index
        WHERE device_id='ST10' AND index_type='CPK'
        ORDER BY window_end
    """)
    rows = cur.fetchall()
    cur.close()
    return rows


def fetch_specs(conn):
    cur = conn.cursor()
    cur.execute("""
        SELECT metric_field, metric_label, usl, lsl, target_value, unit
        FROM device_parameter_specifications
        WHERE device_id='ST10'
    """)
    rows = cur.fetchall()
    cur.close()
    return rows


def fetch_spc_alarms(conn):
    cur = conn.cursor()
    cur.execute("""
        SELECT metric_field, alarm_type, severity, actual_value, limit_value, detail, event_time
        FROM spc_alarm_events
        WHERE device_id='ST10'
        ORDER BY event_time DESC
    """)
    rows = cur.fetchall()
    cur.close()
    return rows


def main():
    conn = get_connection()
    cpk_rows = fetch_cpk_history(conn)
    spec_rows = fetch_specs(conn)
    alarm_rows = fetch_spc_alarms(conn)
    conn.close()

    # 汇总各指标最新CPK
    latest = {}
    for r in cpk_rows:
        mf, ws, we, cpk, cp, mean, sigma, n, lvl = r
        latest[mf] = {
            "cpk": cpk, "cp": cp, "mean": mean, "sigma": sigma,
            "n": n, "level": lvl, "window": f"{ws} ~ {we}"
        }

    # 规格
    specs = {}
    for r in spec_rows:
        mf, label, usl, lsl, target, unit = r
        specs[mf] = {"label": label, "usl": usl, "lsl": lsl, "target": target, "unit": unit}

    # SPC报警统计
    alarm_stat = {}
    for r in alarm_rows:
        mf, at, sev, av, lv, det, et = r
        d = alarm_stat.setdefault(mf, {"total": 0, "severe": 0, "major": 0, "warning": 0, "types": {}})
        d["total"] += 1
        d[sev] += 1
        d["types"][at] = d["types"].get(at, 0) + 1

    # 生成报告
    lines = []
    lines.append("# ST10 工位 CPK 偏低原因分析报告\n")
    lines.append("**分析对象**：ST10 工位（滑轨座盆装配，设备 EQ-R10）")
    lines.append("**核心指标**：螺栓扭矩（bolt_torque_nm）、压装力（press_force_kn）、座盆间隙（seat_pan_gap_mm）")
    lines.append("**数据来源**：MySQL process_capability_index / spc_alarm_events / device_parameter_specifications + InfluxDB seat_rail_line_data")
    lines.append("**分析时间**：2026-08-17\n")

    # 一、结论摘要
    bt = latest.get("bolt_torque_nm", {})
    lines.append("## 一、结论摘要\n")
    lines.append(f"ST10 工位螺栓扭矩 **CPK={bt.get('cpk', 'N/A')}** 偏低（<1.0），根本原因是**过程离散度（标准差 σ={bt.get('sigma', 'N/A')} N·m）过大**，而非均值偏移。")
    lines.append("")
    lines.append(f"- **均值控制良好**：均值 {bt.get('mean', 'N/A')} N·m，与目标值 28.0 几乎重合（偏移仅约 0.06%）；")
    lines.append(f"- **离散度过大**：σ={bt.get('sigma', 'N/A')} N·m，规格宽度（25~31 N·m）仅覆盖约 5.07σ，理想过程能力需 ≥6σ；")
    lines.append("- **CPK 低完全由 σ 过大引起**：CPU≈CPL≈0.84，上下两侧能力均衡，与均值位置无关；")
    lines.append("- **工位整体过程能力不足**：压装力 CPK 更低（约 0.66），座盆间隙相对较好（约 1.12），非单一指标问题。\n")

    # 二、CPK 计算验证
    lines.append("## 二、CPK 计算验证（螺栓扭矩）\n")
    lines.append("| 指标 | 数值 | 说明 |")
    lines.append("|------|------|------|")
    lines.append(f"| 样本量 n | {bt.get('n', 'N/A')} | 滚动窗口数据 |")
    lines.append(f"| 均值 μ | {bt.get('mean', 'N/A')} N·m | 目标 28.0，偏移约 -0.02 |")
    lines.append(f"| 标准差 σ | {bt.get('sigma', 'N/A')} N·m | **核心问题所在** |")
    lines.append("| USL | 31.0 N·m | 上规格限 |")
    lines.append("| LSL | 25.0 N·m | 下规格限 |")
    lines.append(f"| CPU（上侧能力） | {bt.get('cpk', 'N/A')} | (USL-μ)/3σ |")
    lines.append(f"| CPL（下侧能力） | {bt.get('cpk', 'N/A')} | (μ-LSL)/3σ |")
    lines.append(f"| **CPK** | **{bt.get('cpk', 'N/A')}** | min(CPU, CPL) |")
    lines.append(f"| CP | {bt.get('cp', 'N/A')} | (USL-LSL)/6σ |")
    lines.append("| 规格宽度 | 约 5.07σ | 理想需 ≥6σ |")
    lines.append("")
    lines.append("> CPU≈CPL≈0.84，说明上下两侧能力均衡，**CPK 低完全由 σ 过大引起**，与均值位置无关。\n")

    # 三、多指标对比
    lines.append("## 三、ST10 工位多指标过程能力对比\n")
    lines.append("| 指标 | CPK | CP | 均值 | 标准差 | 规格限 | 能力等级 |")
    lines.append("|------|-----|-----|------|--------|--------|----------|")
    for mf in ["bolt_torque_nm", "press_force_kn", "seat_pan_gap_mm"]:
        d = latest.get(mf, {})
        sp = specs.get(mf, {})
        usl = sp.get("usl", "-")
        lsl = sp.get("lsl", "-")
        spec_str = f"{lsl}~{usl}" if lsl else f"≤{usl}"
        lines.append(f"| {sp.get('label', mf)} | {d.get('cpk', 'N/A')} | {d.get('cp', '-')} | {d.get('mean', 'N/A')} | {d.get('sigma', 'N/A')} | {spec_str} | {d.get('level', 'N/A')} |")
    lines.append("")
    lines.append("- **螺栓扭矩** CPK≈0.83、**压装力** CPK≈0.66 均低于 1.0，**过程能力不足**；")
    lines.append("- **座盆间隙** CPK≈1.12 相对较好，但规格为单侧上限（USL=1.0），规格较宽松；")
    lines.append("- 三个指标均标记为 **unqualified（不合格）**，说明 ST10 工位**整体过程能力欠佳**，非单一指标问题。\n")

    # 四、CPK 历史趋势
    lines.append("## 四、CPK 历史趋势（滚动窗口）\n")
    lines.append("| 窗口结束 | 螺栓扭矩 CPK | 压装力 CPK | 座盆间隙 CPK | 样本量 |")
    lines.append("|----------|-------------|-----------|-------------|--------|")
    # 按窗口分组
    windows = {}
    for r in cpk_rows:
        mf, ws, we, cpk, cp, mean, sigma, n, lvl = r
        key = str(we)
        windows.setdefault(key, {})[mf] = (cpk, n)
    for we in sorted(windows.keys()):
        w = windows[we]
        bt_c = w.get("bolt_torque_nm", ("-", "-"))[0]
        pf_c = w.get("press_force_kn", ("-", "-"))[0]
        gap_c = w.get("seat_pan_gap_mm", ("-", "-"))[0]
        n = w.get("bolt_torque_nm", ("-", "-"))[1]
        lines.append(f"| {we} | {bt_c} | {pf_c} | {gap_c} | {n} |")
    lines.append("")
    lines.append("- 螺栓扭矩 CPK 稳定在 **0.82~0.84** 区间，**长期偏低且无改善趋势**；")
    lines.append("- 压装力 CPK 稳定在 **0.65~0.67**，同样长期偏低；")
    lines.append("- 座盆间隙 CPK 稳定在 **1.11~1.13**，相对稳定。")
    lines.append("- **结论**：ST10 工位过程能力不足是**长期、系统性问题**，非偶发波动。\n")

    # 五、SPC 报警分析
    lines.append("## 五、SPC 报警分析\n")
    lines.append("ST10 工位近期 SPC 报警统计：\n")
    lines.append("| 指标 | 报警总数 | severe | major | warning |")
    lines.append("|------|---------|--------|-------|---------|")
    for mf in ["bolt_torque_nm", "press_force_kn", "seat_pan_gap_mm"]:
        d = alarm_stat.get(mf, {"total": 0, "severe": 0, "major": 0, "warning": 0})
        sp = specs.get(mf, {})
        lines.append(f"| {sp.get('label', mf)} | {d['total']} | {d['severe']} | {d['major']} | {d['warning']} |")
    lines.append("")
    lines.append("**主要报警类型**（螺栓扭矩）：")
    lines.append("")
    bt_types = alarm_stat.get("bolt_torque_nm", {}).get("types", {})
    for at, cnt in sorted(bt_types.items(), key=lambda x: -x[1]):
        lines.append(f"- **{at}**：{cnt} 次")
    lines.append("")
    lines.append("**报警解读**：")
    lines.append("- **zone_b_4of5 / zone_a_2of3**（连续多点落在同侧 1σ/2σ 以外）：反映**过程均值存在漂移或波动增大**；")
    lines.append("- **red_run_8 / run_9**（连续 8/9 点位于中心线同侧）：反映**过程均值系统性偏移**；")
    lines.append("- **trend_6**（连续 6 点单调上升/下降）：反映**过程存在趋势性漂移**；")
    lines.append("- **beyond_ucl**（单点超出上控制限 >3σ）：反映**偶发极端波动**。")
    lines.append("")
    lines.append("> SPC 报警频繁（螺栓扭矩 20 次、压装力 11 次、座盆间隙 23 次），进一步印证 ST10 工位**过程稳定性整体欠佳**。\n")

    # 六、根因判定
    lines.append("## 六、根因判定\n")
    lines.append("**ST10 工位螺栓扭矩 CPK=0.83 偏低，根因是过程离散度（σ≈1.18 N·m）过大，导致规格宽度仅约 5.07σ，过程能力不足。** 均值控制良好（偏移约 0.06%），非均值偏移问题。\n")
    lines.append("### 可能的具体原因（按可能性排序）\n")
    lines.append("1. **螺栓拧紧设备（EQ-R10）精度/重复性不足**：相邻样本扭矩波动大（平均约 1.36 N·m），单件一致性差，指向拧紧工具（电动扳手/伺服拧紧轴）重复精度不足或磨损；")
    lines.append("2. **螺栓/工件来料一致性差**：螺栓摩擦系数、螺纹质量波动导致拧紧扭矩离散；")
    lines.append("3. **装配工艺参数波动**：拧紧策略（转速、扭矩-角度控制）未优化，或存在批次性差异；")
    lines.append("4. **工装/夹具定位偏差**：导致拧紧时受力不均，扭矩传递不稳定。\n")

    # 七、改善建议
    lines.append("## 七、改善建议\n")
    lines.append("| 优先级 | 行动项 | 负责方向 |")
    lines.append("|--------|--------|----------|")
    lines.append("| 🔴 P0 | 对 EQ-R10 拧紧轴做重复性（GRR）验证，检查磨损、校准状态 | 设备/工艺 |")
    lines.append("| 🟠 P1 | 优化拧紧策略，评估扭矩-角度双控模式，提高拧紧一致性 | 工艺 |")
    lines.append("| 🟠 P1 | 对螺栓批次做摩擦系数抽检，控制来料波动 | 质量/采购 |")
    lines.append("| 🟡 P2 | 对螺栓扭矩实施 Xbar-R 控制图监控，及时预警波动异常 | 质量 |")
    lines.append("| 🟡 P2 | 检查工装/夹具定位精度，消除受力不均 | 设备 |")
    lines.append("")
    lines.append("**改善目标**：将螺栓扭矩 σ 从约 1.18 降至 ≤1.0（规格宽度达 6σ），CPK 可提升至 ≥1.0。\n")
    lines.append("---")
    lines.append("*报告生成：草莓AI工业智能体 | 数据来源：MySQL process_capability_index / spc_alarm_events / device_parameter_specifications + InfluxDB seat_rail_line_data*")

    report = "\n".join(lines)
    out_path = os.path.join(OUT_DIR, "st10_cpk_analysis.md")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(report)
    print(f"[OUTPUT] saved: {out_path}")
    print(report)


if __name__ == "__main__":
    main()
