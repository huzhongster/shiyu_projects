---
name: health-inspection
description: >
  设备健康探测检测技能。对产线设备（单台或设备群）的多维数据做综合健康
  扫描与诊断：系统事件健康度（PLC断连/线程崩溃/读取失败）、生产节拍
  稳定性、视觉检测良率、偏移量漂移、OEE 水平，输出结构化自然语言健康
  巡检报告（Markdown → PDF）。适用于"健康巡检/体检/运行状态怎么样/
  有没有异常"类问题；不输出单一健康评分（评分类走其他能力）。
license: MIT
allowed_tools:
  - execute_sqls
---

# 设备健康探测检测技能

## 技能概述

本技能对设备做**多维健康扫描**，模拟"体检"流程：先按维度采集指标，再逐维
判定健康状态（正常/关注/异常），最后汇总为自然语言健康巡检报告。

核心方法论（移植自 healthy workflow）：
1. **实体澄清**：从用户问题中提取 设备/工位标识（如 CNC-01、V11 工站）、
   时间范围（缺省最近 7 天）、关注症状（如"偏移变大"）。
2. **任务拆解**：把"健康巡检"拆解为若干**可验证子检查项**，每个子项必须
   关联具体数据列（如 `system_events.event_type`、`production_cycles.duration_ms`）。
3. **并行取数**：每个子检查项生成一条 SQL，一次性交给 `execute_sqls` 批量执行。
4. **健康判定**：脚本对每个维度输出 状态（✅正常 / ⚠️关注 / ❌异常）+ 证据。
5. **报告汇总**：生成 Markdown 巡检报告 → PDF。

## 数据源映射

| 健康维度 | 数据来源 | 关键列 |
|---------|---------|--------|
| 系统事件健康 | `testdb.system_events` | `event_type`（plc_disconnect / thread_crash / plc_read_fail / offline_warning） |
| 节拍稳定性 | `testdb.production_cycles` | `duration_ms`、`func_name` |
| 视觉良率 | `testdb.production_cycles` | `vp_is_ok`、`vp_station` |
| 偏移漂移 | `testdb.production_cycles` | `vp_offset_x/y/a`、`vp_offset_type` |
| OEE 水平 | `testdb.oee_daily_summary` | `oee_pct`、`availability_pct`、`breakdown_min` |
| 时序原始信号 | InfluxDB（可选） | 温度/振动等 bucket 数据 |

> 表结构详情见 `dict/field_metadata.json`、`dict/system_events_metadata.json`、
> `dict/oee_daily_summary_meta.json`。

## 工作流程

### 步骤 1：取数（execute_sqls）

按需要的维度构造 SQL（时间范围替换为实际值），示例：

```json
{"sqls": [
  {"table": "health_events", "sql": "SELECT log_date, event_type, COUNT(*) AS cnt FROM testdb.system_events WHERE log_date BETWEEN '2026-07-01' AND '2026-07-18' AND event_type IN ('plc_disconnect','thread_crash','plc_read_fail','offline_warning','system_offline') GROUP BY log_date, event_type ORDER BY log_date"},
  {"table": "takt", "sql": "SELECT log_date, func_name, AVG(duration_ms) AS avg_ms, STDDEV(duration_ms) AS std_ms, COUNT(*) AS cnt FROM testdb.production_cycles WHERE log_date BETWEEN '2026-07-01' AND '2026-07-18' AND duration_ms IS NOT NULL GROUP BY log_date, func_name"},
  {"table": "quality", "sql": "SELECT log_date, vp_station, SUM(vp_is_ok=1) AS ok_cnt, SUM(vp_is_ok=0) AS ng_cnt FROM testdb.production_cycles WHERE log_date BETWEEN '2026-07-01' AND '2026-07-18' AND vp_is_ok IS NOT NULL GROUP BY log_date, vp_station"},
  {"table": "offset", "sql": "SELECT log_date, vp_station, AVG(vp_offset_x) AS avg_dx, AVG(vp_offset_y) AS avg_dy, MAX(ABS(vp_offset_x)) AS max_dx, SUM(vp_offset_type=2) AS abnormal_cnt FROM testdb.production_cycles WHERE log_date BETWEEN '2026-07-01' AND '2026-07-18' AND vp_offset_type IS NOT NULL AND vp_offset_type != 65535 GROUP BY log_date, vp_station"},
  {"table": "oee", "sql": "SELECT report_date, machine_id, oee_pct, availability_pct, performance_pct, quality_pct, breakdown_min FROM testdb.oee_daily_summary WHERE report_date BETWEEN '2026-07-01' AND '2026-07-18'"}
]}
```

如需时序原始信号（温度/振动曲线），走 InfluxDB 脚本（shell 相对路径）：

```bash
python3 skills/influxdb-skill/scripts/query_data.py --help
```

### 步骤 2：运行健康分析脚本

```bash
python3 skills/health-inspection/scripts/health_inspection_analysis.py \
  --events-csv <health_events csv> --takt-csv <takt csv> \
  --quality-csv <quality csv> --offset-csv <offset csv> --oee-csv <oee csv> \
  --output-dir log/output
```

CSV 参数均可选，缺省的维度会在报告中标记"未检查"。脚本输出：
- `health_events_trend.png` / `health_takt_stability.png` / `health_quality_ng.png` 图表
- `health_summary.json` — 各维度状态与证据（组装报告用）

### 步骤 3：组装 Markdown 报告并转 PDF（供前端下载）

报告保存到 `data/health_inspection_report_{YYYYMMDD}.md`，结构：
巡检对象与时间范围 → 健康总评（各维度状态一览表）→ 分维度检查详情
（现象/证据数据/判定依据）→ 异常项处置建议。

生成 `.md` 报告后，**必须**调用 `finalize_capacity_report(md_path)` 工具转换为 PDF：

```
finalize_capacity_report(md_path="data/health_inspection_report_{YYYYMMDD}.md")
```

工具返回结构化 JSON（包含 md/pdf 虚拟路径），服务端据此自动构造前端可下载的
`/download?filename=xxx` 链接返回给客户端：

```json
{
  "result": true,
  "md": "/deepagent_plc/data/health_inspection_report_20260721.md",
  "pdf": "/deepagent_plc/data/health_inspection_report_20260721.pdf"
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

## 健康判定阈值（脚本内置，可按需调整）

| 维度 | ⚠️关注 | ❌异常 |
|------|--------|--------|
| 严重事件（断连/崩溃） | 日均 ≥1 次 | 日均 ≥5 次或单日 ≥20 次 |
| 节拍波动 | CV（变异系数）> 15% | CV > 30% 或均值日间漂移 > 20% |
| 视觉 NG 率 | > 2% | > 5% |
| 偏移异常占比 | abnormal_cnt 占比 > 1% | > 3% 或最大偏移持续增大 |
| OEE | < 75% | < 60% 或连续 3 日下降 |
