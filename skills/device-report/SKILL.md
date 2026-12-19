---
name: device-report
description: >
  设备/设备群整体分析报告技能。对单台设备或一类设备做全面运行综合评估，
  汇总生产产出、节拍表现、质量良率、系统事件、OEE 水平等多维度信息，
  生成结构化的自然语言"运行报告/综合报告/运行概况"（Markdown → PDF）。
  适用于"给X生成运行报告/整体运行情况/近期运行分析/综合表现"类问题；
  强调多维汇总叙述，而非单点数值查询或图表展示。
license: MIT
allowed_tools:
  - execute_sqls
---

# 设备整体分析报告技能

## 技能概述

本技能对设备（个体或群体）的运行状态做**全景式综合报告**，输出连续可读的
自然语言报告。区别于健康巡检（偏"体检结论/异常判定"），本技能侧重**运行
概况的全面叙述与数据支撑**，覆盖产出、效率、质量、稳定性、事件五大板块。

核心方法论（移植自 report workflow）：
1. **实体澄清**：提取设备/设备类、时间范围（缺省最近 7 天）、报告侧重点。
2. **任务拆解**：把"整体报告"拆解为若干分析子项，每项关联具体数据列，
   保存为可验证子任务。
3. **并行取数**：各子项 SQL 一次性交 `execute_sqls` 批量执行。
4. **数据探查 + 绘图**：脚本对各板块出图（产出趋势、节拍、良率、事件）。
5. **报告汇总**：组装 Markdown 综合报告 → PDF。

## 数据源映射

| 报告板块 | 数据来源 | 关键列 |
|---------|---------|--------|
| 生产产出 | `testdb.oee_daily_summary` / `oee_production_records` | `total_output_qty`、`good_qty` |
| 节拍表现 | `testdb.production_cycles` | `duration_ms`、`func_name` |
| 质量良率 | `testdb.production_cycles` / `oee_quality_inspections` | `vp_is_ok`、缺陷类型 |
| 系统事件 | `testdb.system_events` | `event_type`、`event_detail` |
| OEE 综合 | `testdb.oee_daily_summary` | `oee_pct`、三要素、六大损失% |
| 时序原始信号 | InfluxDB（可选） | 温度/振动 bucket 数据 |

> 表结构详情见 `dict/` 下各 `*_meta.json`。

## 工作流程

### 步骤 1：取数（execute_sqls）

按报告板块构造 SQL（替换实际时间/设备），示例：

```json
{"sqls": [
  {"table": "output", "sql": "SELECT report_date, machine_id, total_output_qty, good_qty, oee_pct, availability_pct, performance_pct, quality_pct FROM testdb.oee_daily_summary WHERE report_date BETWEEN '2026-07-01' AND '2026-07-18' ORDER BY report_date"},
  {"table": "takt", "sql": "SELECT func_name, AVG(duration_ms) AS avg_ms, MIN(duration_ms) AS min_ms, MAX(duration_ms) AS max_ms, COUNT(*) AS cnt FROM testdb.production_cycles WHERE log_date BETWEEN '2026-07-01' AND '2026-07-18' AND duration_ms IS NOT NULL GROUP BY func_name"},
  {"table": "events", "sql": "SELECT event_type, COUNT(*) AS cnt FROM testdb.system_events WHERE log_date BETWEEN '2026-07-01' AND '2026-07-18' GROUP BY event_type ORDER BY cnt DESC"}
]}
```

如需时序原始信号，走 InfluxDB 脚本（shell 相对路径）：

```bash
python3 skills/influxdb-skill/scripts/query_data.py --help
```

### 步骤 2：运行报告分析脚本

```bash
python3 skills/device-report/scripts/device_report_analysis.py \
  --output-csv <output csv> --takt-csv <takt csv> --events-csv <events csv> \
  --output-dir log/output
```

CSV 参数均可选。脚本输出：
- `report_output_trend.png` / `report_takt_bar.png` / `report_events_pie.png`
- `report_summary.json` — 各板块统计（组装报告用）

### 步骤 3：组装 Markdown 报告并转 PDF（供前端下载）

报告保存到 `data/device_report_{YYYYMMDD}.md`，建议结构：
报告摘要（TL;DR）→ 生产产出 → 效率与 OEE → 节拍表现 → 质量良率 →
系统事件 → 综合结论与建议。

生成 `.md` 报告后，**必须**调用 `finalize_capacity_report(md_path)` 工具转换为 PDF：

```
finalize_capacity_report(md_path="data/device_report_{YYYYMMDD}.md")
```

工具返回结构化 JSON（包含 md/pdf 虚拟路径），服务端据此自动构造前端可下载的
`/download?filename=xxx` 链接返回给客户端：

```json
{
  "result": true,
  "md": "/deepagent_plc/data/device_report_20260721.md",
  "pdf": "/deepagent_plc/data/device_report_20260721.pdf"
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
