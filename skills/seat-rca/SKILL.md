---
name: seat-rca
description: >
  座椅产线根本原因分析 (RCA) 技能。给定异常工位/设备 ID，自动收集其上游链路所有设备的
  InfluxDB 时序数据，进行多维度时序分析（Z-score 异常检测、趋势分析、波动排序、
  异常传播路径追溯），并生成结构化 Markdown/PDF 根因分析报告。
allowed_tools:
  - run_in_terminal
  - create_file
  - read_file
---

# 座椅产线 RCA 根因分析技能 (seat-rca)

## 技能概述

当产线出现异常时，本技能自动执行以下流程：

```
用户报告异常设备
    ↓
Phase 1: 数据收集 — 获取目标工位 + 所有上游的 InfluxDB 时序数据
    ↓
Phase 2: 时序分析 — Z-score 异常检测、波动排序、传播路径追溯
    ↓
Phase 3: 报告生成 — Markdown 报告 + 可选 PDF 转换
```

### 核心能力

| 能力 | 说明 | 脚本 |
|------|------|------|
| 上游数据收集 | 自动识别上游链路并取数 | `collect_upstream_metrics.py` |
| 异常检测 | Z-score 离群点检测 | `rca_timeseries_analysis.py` |
| 波动排序 | 按变异系数(CV)排名设备 | `rca_timeseries_analysis.py` |
| 传播追溯 | 识别最早异常发生的工位 | `rca_timeseries_analysis.py` |
| 报告生成 | Markdown 结构报告 | `rca_report_generator.py` |
| 一键 RCA | 收集→分析→报告全流程 | `run_rca.py` |

## 目录结构

```
seat-rca/
├── SKILL.md                          # 本文件
└── scripts/
    ├── run_rca.py                    # 一键 RCA 主入口
    ├── collect_upstream_metrics.py   # 上游指标收集器
    ├── rca_timeseries_analysis.py    # 时序异常分析引擎
    └── rca_report_generator.py       # 报告生成器
```

## 使用方法

### 1. 基础 RCA（终端输出摘要）
```bash
cd skills/seat-rca/scripts
python run_rca.py FS07
```

### 2. 保存 Markdown 报告
```bash
python run_rca.py FS07 --save-report
```

### 3. 生成 PDF 报告
```bash
python run_rca.py FS07 --pdf
```

### 4. 自定义时间窗口
```bash
python run_rca.py FS07 --start -6h --pdf
python run_rca.py FS06 --start "2026-07-31T00:00:00Z" --end "2026-07-31T12:00:00Z"
```

### 5. JSON 格式输出（供 SubAgent 消费）
```bash
python run_rca.py FS07 --json
```

### 6. 分步执行（调试用）
```bash
# Step 1: 收集数据
python collect_upstream_metrics.py FS07 --summary --json > /tmp/collected.json

# Step 2: 运行分析（需编程调用，见下方 API）
```

## 分析维度说明

### 1. Z-score 异常检测
对每个字段的数值序列计算 Z-score，超过阈值（默认 2.0）标记为异常点。

### 2. 趋势检测
对每段时间序列做线性回归，检测是否有显著上升/下降趋势 (R² > 0.5)。

### 3. 变异系数 (CV) 排序
CV = 标准差 / 均值。CV 越高的设备数据越不稳定，按 CV 排名找出波动最大的设备。

### 4. 异常传播追溯
按工艺流从源头到底端，找到第一个出现显著异常的工位，标记为潜在根因。

## 报告结构

生成的 Markdown 报告包含以下章节：
1. **报告概览** — 时间、目标设备、分析窗口
2. **拓扑上下文** — 上下游关系、设备关联
3. **异常发现** — 排序后的 findings（严重程度分级）
4. **上游设备指标摘要** — 表格形式
5. **异常传播路径分析** — 从源头到目标的分数变化
6. **建议措施** — 可操作的排查建议
7. **附录：原始数据** (可选)

## 依赖

- `../_shared/seat_topology.py` — 拓扑遍历
- `../seat-device-query/scripts/seat_device_query.py` — InfluxDB 数据查询
- InfluxDB 2.x: `seat_line_data` bucket
- PDF 转换: 项目已有的 `md2pdf.py` 或系统 `pandoc`
