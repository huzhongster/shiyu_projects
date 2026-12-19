---
name: complex-analysis
description: >
  复杂数据分析报告技能。处理超出简单 SQL 能力的高级分析需求：复杂统计
  （标准差/分位数/Z-Score/3σ）、异常检测（孤立森林/聚类）、相关性与
  回归、频谱/趋势/变点、高级时间序列处理、自定义加权评分等，走
  "SQL 拉数 → Python 科学计算 → 图表 → 报告"路径（Markdown → PDF）。
  适用于明确需要算法/建模/复杂逻辑/多步推理的分析；简单检索聚合请走
  常规 text2sql，产能OEE走 capacity-analysis，根因走 root-cause-analysis。
license: MIT
allowed_tools:
  - execute_sqls
---

# 复杂数据分析技能

## 技能概述

本技能承接**复杂度较高、SQL 无法直接表达**的分析需求，先判定走
`sql_query` 还是 `python_code`，复杂需求统一走 Python 科学计算路径。

核心方法论（移植自 complex workflow 的复杂度路由）：

### 复杂度判定（sql_query vs python_code）

**🟢 走 SQL（简单）**：基础检索/过滤/排序 + 简单聚合（SUM/AVG/MAX/MIN/COUNT）
+ 简单分组。这类请求不必用本技能，直接 text2sql 即可。

**🔴 走 Python（复杂，本技能）**：
- **复杂统计与算法**：标准差、方差、分位数、Z-Score、3σ、孤立森林、
  K-Means 聚类、FFT 频谱、相关性分析、回归分析。
- **状态机与业务逻辑**：连续启停识别、真实 OEE（扣计划停机）、微停顿区分、
  动态阈值、多信号联合逻辑（A 高 且 B 低 持续 5 分钟）。
- **高级时序处理**：复杂滑窗、趋势外推、缺失插值、去噪、重采样对齐、变点检测。
- **预测与仿真**：ARIMA/Prophet/LSTM、剩余寿命 RUL、蒙特卡洛。
- **可视化**：明确要求画图（双 Y 轴、热力图、频谱图等）。
- **自定义公式/加权评分**：分段函数、加权健康评分、成本模型。

## 数据源映射

| 分析对象 | 数据来源 | 说明 |
|---------|---------|------|
| 生产周期/节拍/偏移 | `testdb.production_cycles` | `duration_ms`、`vp_offset_*`、坐标列 |
| 系统事件序列 | `testdb.system_events` | `event_type`、`full_datetime` |
| OEE / 损失 | `testdb.oee_daily_summary` 等五表 | 见 capacity-analysis |
| 时序原始信号 | InfluxDB（可选） | 温度/振动等高频点，走 shell 脚本 |

> 复杂分析样例见 `dict/complex_analysis_samples.json`。

## 工作流程

### 步骤 1：判定复杂度并拉数

确认走 python_code 后，用 `execute_sqls` 拉取分析所需明细（尽量拉原始/
中等粒度数据，让 Python 侧做复杂计算），导出 CSV。示例（拉节拍明细做异常检测）：

```json
{"sqls": [
  {"table": "cycles", "sql": "SELECT full_datetime, func_name, duration_ms FROM testdb.production_cycles WHERE log_date BETWEEN '2026-07-01' AND '2026-07-18' AND duration_ms IS NOT NULL ORDER BY full_datetime"}
]}
```

如需 InfluxDB 高频时序，走 shell 相对路径：

```bash
python3 skills/influxdb-skill/scripts/query_data.py --help
```

### 步骤 2：运行复杂分析脚本

内置通用脚本支持多种方法（method）：

```bash
python3 skills/complex-analysis/scripts/complex_analysis.py \
  --csv <input csv> --value-col duration_ms --time-col full_datetime \
  --method zscore --output-dir log/output
```

支持的 `--method`：
- `zscore` / `3sigma` — 基于标准差的离群点检测
- `iqr` — 四分位距离群检测
- `iforest` — 孤立森林异常检测（需 scikit-learn，缺失时自动回退 3sigma）
- `rolling` — 滑动窗口均值/标准差 + 越界点（`--window` 指定窗口）
- `corr` — 多列相关性矩阵（`--value-col` 传逗号分隔多列）

脚本输出对应 PNG 图表 + `complex_summary.json`（异常点/统计量/结论）。

若内置方法不满足（如 ARIMA 预测、K-Means、FFT、自定义加权评分），
**依据用户意图动态生成 Python 脚本**并用 shell 执行，读取步骤 1 的 CSV，
把图表和中间结果写到 `log/output/`。

### 步骤 3：组装 Markdown 报告并转 PDF（供前端下载）

报告保存到 `data/complex_analysis_report_{YYYYMMDD}.md`，建议结构：
分析目标与方法 → 数据概况 → 算法结果（异常点/统计量/图表）→
业务解读 → 结论与建议。

生成 `.md` 报告后，**必须**调用 `finalize_capacity_report(md_path)` 工具转换为 PDF：

```
finalize_capacity_report(md_path="data/complex_analysis_report_{YYYYMMDD}.md")
```

工具返回结构化 JSON（包含 md/pdf 虚拟路径），服务端据此自动构造前端可下载的
`/download?filename=xxx` 链接返回给客户端：

```json
{
  "result": true,
  "md": "/deepagent_plc/data/complex_analysis_report_20260721.md",
  "pdf": "/deepagent_plc/data/complex_analysis_report_20260721.pdf"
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
