---
name: capacity-analysis
description: >
  OEE 产能效益分析技能。基于 MySQL 数据库中的 OEE 五张核心表，
  提供 OEE 统计、趋势分析、设备对比、六大损失、质量缺陷、停机帕累托、
  改善建议等多维度产能效益分析，支持图表生成和 PDF 报告输出。
license: MIT
allowed_tools:
  - execute_sqls
---

# OEE 产能效益分析技能

## 技能概述

本技能用于对 OEE（整体设备效率）五张核心数据库表进行多维度产能效益分析。
支持从简单 SQL 指标查询到复杂数据拉取 + Python 图表生成的混合分析模式。
最终输出包含图表的 Markdown 报告，并自动转换为 PDF 返回给客户端。

## 适用场景

- 用户询问整体 OEE 概况、设备效率排名
- 用户需要 OEE 趋势分析、六大损失分析
- 用户想了解产能产量、质量缺陷分布
- 用户需要停机原因帕累托分析
- 用户需要产能改善建议
- 用户指定时间范围和设备筛选进行分析

## 五张 OEE 核心表

| 表名 | 用途 | 参考行数 |
|------|------|----------|
| `oee_machine_config` | 设备基础配置（5台设备） | 5 |
| `oee_daily_summary` | 每日OEE汇总快照（最常用） | ~3127 |
| `oee_production_records` | 每班次生产记录明细 | ~5777 |
| `oee_downtime_events` | 停机事件明细 | ~10899 |
| `oee_quality_inspections` | 质量检验记录 | ~11425 |

> 表的元信息 JSON 文件位于 `dict/` 目录下，包含字段说明、样例数据和常用查询。

## 输入参数

| 参数 | 类型 | 必填 | 说明 | 示例 |
|------|------|------|------|------|
| intent | string | 是 | 分析意图 (E1-E10) | E1 |
| start_date | string | 否 | 起始日期，默认30天前 | `2026-01-01` |
| end_date | string | 否 | 结束日期，默认今天 | `2026-06-30` |
| machines | string | 否 | 设备筛选，逗号分隔，默认 ALL | `CNC-01,STP-01` |
| shift | string | 否 | 班次筛选 (仅班次分析) | `早班` |

## 工作流程

### 步骤 1: 解析意图

根据用户输入，从以下意图中匹配：
- E1: OEE 概览统计
- E2: 设备 OEE 对比排名
- E3: OEE 趋势分析
- E4: 六大损失分析
- E5: 产能/产出分析
- E6: 质量损失分析
- E7: 班次对比分析
- E8: 停机原因分析
- E9: 改善建议生成
- E10: 目标达成分析

### 步骤 2: 判断复杂度并获取数据

**简单查询 (E1/E2/E5/E7/E10):**
直接使用 `execute_sqls` 工具执行 SQL 查询，解析结果后组装 Markdown 报告。

**复杂分析 (E3/E4/E6/E8/E9):**
1. 先用 `execute_sqls` 拉取相关时间范围的明细数据导出为 CSV 文件
2. 调用 `skills/capacity-analysis/scripts/` 下的 Python 分析脚本
3. 脚本生成 PNG/JPG 图表
4. 组装包含图表的 Markdown 报告

### 步骤 3: 生成报告

调用 `capacity_report_generator.py` 生成完整 Markdown 报告，或手动组装。

报告保存路径：`data/capacity_analysis_report_{YYYYMMDD}.md`

### 步骤 4: 转换为 PDF 并返回下载链接

生成 `.md` 报告后，**必须**调用 `finalize_capacity_report(md_path)` 工具将其转换为 PDF：

```
finalize_capacity_report(md_path="data/capacity_analysis_report_{YYYYMMDD}.md")
```

工具返回结构化 JSON（包含 md/pdf 虚拟路径），服务端据此自动构造前端可下载的
`/download?filename=xxx` 链接返回给客户端：

```json
{
  "result": true,
  "md": "/deepagent_plc/data/capacity_analysis_report_20260721.md",
  "pdf": "/deepagent_plc/data/capacity_analysis_report_20260721.pdf"
}
```

失败时返回 `{"result": false, "error": "..."}`，此时仍向用户返回 Markdown
报告内容，并说明 PDF 生成失败原因。

## 预置分析脚本

| 脚本 | 功能 | 输入 | 输出 |
|------|------|------|------|
| `capacity_trend_analysis.py` | OEE 趋势折线图 | CSV (daily_summary) | trend_oee.png, trend_components.png |
| `capacity_equipment_compare.py` | 设备柱状图+雷达图 | CSV (daily_summary) | equip_bar.png, equip_radar.png |
| `capacity_loss_analysis.py` | 六大损失+停机帕累托 | CSV | loss_stacked.png, downtime_pareto.png |
| `capacity_quality_analysis.py` | 质量缺陷帕累托+饼图 | CSV (quality_inspections) | defect_pareto.png, defect_pie.png |
| `capacity_report_generator.py` | 生成完整 MD 报告 | 分析数据 dict | capacity_analysis_report_*.md |
| `md2pdf.py` | MD 转 PDF | .md | .pdf |

## 图表输出目录

所有图表和中间 CSV 文件保存到 `log/output/` 目录。

## Markdown 转 PDF

本技能在生成 Markdown 报告后会自动将其转换为 PDF（与 root-cause-analysis 技能
使用同一套增强版转换管线），生成的 PDF 写入 `data/` 目录，供前端用户下载。

**MD → PDF 转换流程**：

1. 读取 Markdown 报告
2. 通过 `markdown2` 将 MD 转为 HTML（启用表格、代码块、脚注等扩展）
3. 注入 Mermaid.js 容器，渲染流程图/饼图/甘特图为矢量图
4. 注入优先级样式（badge 色标 + 表格行高亮），根据 🔴P0/🟠P1/🟡P2/🟢P3 自动着色
5. 使用 Playwright + Chromium 无头浏览器渲染为 A4 PDF（含背景色、页眉页脚）

**行为说明**：

- 每次成功生成 `.md` 报告后，立即调用 `finalize_capacity_report` 将其转换为 PDF。
- 生成的 PDF 路径通过工具返回的 JSON 传给服务端，服务端构造下载链接返回前端。
- 若转换因环境问题失败，系统会记录错误并保留 `.md` 报告，运维可手动运行转换命令补救：

```bash
python skills/capacity-analysis/scripts/md2pdf.py <input_report>.md <output_report>.pdf
```

注意：在某些受限或无沙箱的 Linux 容器中，Chromium 还可能需要额外的系统库
（例如 `libnss3`、`libx11`、`libxss1` 等）。请根据运行环境补装对应依赖。
