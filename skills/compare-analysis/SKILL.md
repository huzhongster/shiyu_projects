---
name: compare-analysis
description: >
  同比环比对比数据分析报告技能。针对单设备或设备群做深度对比分析：
  同比（与去年同期）、环比（与上一周期）、多设备/多工站横向 PK、
  多时段趋势差异、排名分层，输出差异百分比、趋势一致性、波动归因
  等对比结论报告（Markdown → PDF）。适用于"同比/环比/对比/PK/
  哪个更好/差异分析"类问题；简单两值相减不必用本技能。
license: MIT
allowed_tools:
  - execute_sqls
---

# 同比环比对比数据分析技能

## 技能概述

本技能做**多实体/多时段的深度对比分析**，输出量化差异与归因结论。

核心方法论（移植自 compare workflow）：
1. **模式识别**：先判定"单设备精准分析"（含具体设备/工站 ID）还是
   "类设备全面统计"（含"所有/全部/某类"群体词）。
2. **对比时间提取 SOP**：
   - **环比**：当前周期 vs 上一相邻周期（本月vs上月、本周vs上周）。
   - **同比**：当前周期 vs 去年同期（2026-06 vs 2025-06）。
   - **自定义对比**：用户指定的两个时段或两组实体。
   - 相对时间词（"这个月/上季度/去年"）以当前日期为基准对齐到完整周期。
3. **对齐取数**：两个周期/两组实体各生成一条结构相同的 SQL，批量执行。
4. **对比计算**：脚本计算差异百分比、趋势一致性（相关系数）、波动（CV）。
5. **报告汇总**：对比图 + 差异结论 → Markdown → PDF。

## 数据源映射

| 对比对象 | 数据来源 | 常用指标列 |
|---------|---------|-----------|
| OEE / 效率 | `testdb.oee_daily_summary` | `oee_pct`、三要素、`total_output_qty` |
| 产出 / 班次 | `testdb.oee_production_records` | `actual_output_qty`、`shift_name` |
| 节拍 | `testdb.production_cycles` | `duration_ms`（按 `func_name`/`vp_station` 分组）|
| 良率 | `testdb.production_cycles` | `vp_is_ok` |
| 停机 | `testdb.oee_downtime_events` | 停机时长、原因分类 |
| 时序信号 | InfluxDB（可选） | 温度/振动等（跨期窗口对齐） |

> ⚠️ 列名对照：`oee_daily_summary` 用 `report_date`，`oee_production_records`
> 用 `shift_date`，详见 `dict/` 元信息与 capacity-analysis 技能说明。

## 工作流程

### 步骤 1：对齐取数（execute_sqls）

两个周期各一条 SQL，列结构必须一致，示例（6月 vs 5月环比）：

```json
{"sqls": [
  {"table": "period_a", "sql": "SELECT report_date, machine_id, oee_pct, availability_pct, performance_pct, quality_pct, total_output_qty FROM testdb.oee_daily_summary WHERE report_date BETWEEN '2026-06-01' AND '2026-06-30'"},
  {"table": "period_b", "sql": "SELECT report_date, machine_id, oee_pct, availability_pct, performance_pct, quality_pct, total_output_qty FROM testdb.oee_daily_summary WHERE report_date BETWEEN '2026-05-01' AND '2026-05-31'"}
]}
```

多设备 PK 时改为按设备分组的两份（或一份含 machine_id 的）CSV。

### 步骤 2：运行对比分析脚本

```bash
python3 skills/compare-analysis/scripts/compare_period_analysis.py \
  --csv-a <period_a csv> --csv-b <period_b csv> \
  --label-a "2026年6月" --label-b "2026年5月" \
  --metric oee_pct --date-col report_date --group-col machine_id \
  --output-dir log/output
```

脚本输出：
- `compare_trend.png` — 两期日趋势叠加（按日对齐）
- `compare_group_bar.png` — 分组（设备）均值对比柱状图
- `compare_summary.json` — 差异百分比 / 相关系数 / CV / 分组明细

### 步骤 3：组装 Markdown 报告并转 PDF（供前端下载）

报告保存到 `data/compare_analysis_report_{YYYYMMDD}.md`，建议结构：
对比设定（对象/周期/指标）→ 总体差异结论（差异%、方向）→ 趋势一致性
→ 分组明细对比表 → 波动与归因分析 → 结论与建议。

生成 `.md` 报告后，**必须**调用 `finalize_capacity_report(md_path)` 工具转换为 PDF：

```
finalize_capacity_report(md_path="data/compare_analysis_report_{YYYYMMDD}.md")
```

工具返回结构化 JSON（包含 md/pdf 虚拟路径），服务端据此自动构造前端可下载的
`/download?filename=xxx` 链接返回给客户端：

```json
{
  "result": true,
  "md": "/deepagent_plc/data/compare_analysis_report_20260721.md",
  "pdf": "/deepagent_plc/data/compare_analysis_report_20260721.pdf"
}
```

失败时返回 `{"result": false, "error": "..."}`，此时仍向用户返回 Markdown
报告内容，并说明 PDF 生成失败原因。

**MD → PDF 转换流程**（与 root-cause-analysis 技能同一套增强版管线）：

1. `markdown2` 将 MD 转为 HTML（表格/代码块/脚注扩展）
2. 注入 Mermaid.js 容器，渲染流程图/饼图为矢量图
3. 注入优先级样式（🔴P0/🟠P1/🟡P2/🟢P3 badge 色标 + 行高亮）
4. Playwright + Chromium 无头浏览器渲染为 A4 PDF（含背景色、页眉页脚）

若转换失败，可手动补救：

```bash
python3 skills/capacity-analysis/scripts/md2pdf.py <input>.md <output>.pdf
```

## 结论表述规范

- 差异用**百分比 + 绝对值**双表述："6月日均 OEE 78.2%，环比5月（74.5%）
  提升 3.7 个百分点（+5.0%）"。
- 趋势一致性用相关系数分档：>0.7 高度一致 / 0.3~0.7 中度 / <0.3 弱相关。
- 波动用变异系数（CV）对比，明确指出哪一期/哪台设备更稳定。
