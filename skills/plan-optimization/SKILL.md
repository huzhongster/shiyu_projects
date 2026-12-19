---
name: plan-optimization
description: >
  多约束计划优化技能 (APS 闭环第 3 环)。综合 BOM、库存、在途物料、产能
  (来自产能仿真)、订单优先级、工艺规则等多类约束，用 OR-Tools CP-SAT 做
  多目标数学求解，综合交期/成本/产能/物料齐套生成全局最优生产计划。
  消费产能负荷产物，输出生产计划产物供风险校验与动态重排使用。
license: MIT
argument-hint: '[客户标识/关键词 + 排产时间范围, 如 "座椅 排产 2026下半年"]'
user-invocable: true
disable-model-invocation: false
---

# 多约束计划优化技能

## 技能概述

APS 智能排产闭环的第 3 环，也是核心求解环节。综合多类约束
(产能/物料/交期/工艺) 做多目标优化，输出全局最优生产计划：
每个订单的自制量 / 外协量分配。主求解器 OR-Tools CP-SAT，
不可用时回退按 (优先级, 交期) 的贪心启发式。

分层定位：**L3 技能层**，编排取数 (L1)、引擎 (L2 `engine_optimize`)、
契约读写 (L4)。多目标权重来自客户配置 `priority_weights` (跨客户可调)。

## 适用场景

- 生成月度/季度全局生产计划
- 在产能/物料受限下做自制 vs 外协决策
- 按交期与优先级平衡排产
- 评估不同权重下的计划方案

## 输入参数

| 参数 | 类型 | 必填 | 说明 | 示例 |
|------|------|------|------|------|
| customer | string | 是 | 客户标识或中文关键词 | `座椅` |
| start | string | 是 | 排产订单起始日期 | `2026-07-01` |
| end | string | 是 | 排产订单结束日期 | `2026-12-31` |

## 上游依赖

必须先运行 `capacity-simulation` 生成产能负荷产物：
`log/output/aps/capacity_load_{customer}_{YYYYMMDD}.json`。

## 数据来源 (L1 数仓表)

| 表名 | 用途 |
|------|------|
| `aps_sales_orders` | 待排订单 (优先级 / 交期 / 品类) |
| `aps_bom` | BOM 物料清单 / 工艺路线 |
| `aps_inventory` | 库存 |
| `aps_material_intransit` | 在途物料 |

## 多目标权重 (客户可配)

`priority_weights` 在 `APS_REGISTRY` 中按客户定义：

| 目标 | 说明 |
|------|------|
| `due_date` | 交期达成 (最小化加权延期) |
| `cost` | 综合成本 (最小化外协成本) |
| `capacity` | 产能利用率 |
| `material` | 物料齐套优先 |

## 工作流程

### 步骤 1: 运行计划优化

```bash
python skills/plan-optimization/scripts/cli_optimize.py \
  --customer <客户> --start <YYYY-MM-DD> --end <YYYY-MM-DD>
```

脚本自动：读客户配置+权重 → 读上游产能负荷 → 读订单/BOM/库存/在途 →
CP-SAT 多目标求解 → 写计划产物。

### 步骤 2: 解读计划

产物 `payload.plan` 为逐订单自制/外协分配；`summary` 含自制率、
求解方法 (ortools_cp_sat / greedy_heuristic)。向用户汇总关键分配与外协需求。

## 产物契约

- 阶段码：`plan`
- 路径：`log/output/aps/plan_{customer}_{YYYYMMDD}.json`
- upstream_ref：指向 `capacity_load_{customer}_{YYYYMMDD}.json`
- 结构：`payload:{plan[], summary}`
- 下游：`plan-risk-check` 与 `dynamic-reschedule` 均读取本产物。

## 预置脚本

| 脚本 | 功能 |
|------|------|
| `engine_optimize.py` | L2 纯算法：物料折算 + CP-SAT 多目标求解 + 贪心回退 (可 import) |
| `cli_optimize.py` | L3 编排入口 |

---

## 📕 Markdown 转 PDF（供前端下载）

运行计划优化后，工具**自动**输出富文本 Markdown 报告（执行日志 + 自制率 + 外协占比 + 计划条目概览 + 多目标权重等），并附加 JSON 下载元数据。

**工作流**：

1. 调用 `run_aps_stage(stage="plan", customer="座椅", start="...", end="...")` 执行优化
2. 工具内部自动完成：CLI 执行 → 产物读取 → Markdown 报告生成 → MD→PDF 转换
3. 返回 **富文本 Markdown + JSON 元数据**：
   - 富文本部分包含完整的执行日志、自制率/外协占比表格、计划条目概览等，LLM Agent 可直接呈现给用户
   - JSON 部分含 `md`/`pdf` 下载路径，服务端 `on_tool_end` 自动解析并构造 `/download` 链接
4. 前端同时展示**中间过程内容**和 **PDF 下载按钮**

### 返回结构示例

工具返回 **纯 Markdown 报告**，末尾以 HTML 注释嵌入 JSON 元数据（对 LLM 不可见）：

```
# APS 多约束计划优化 — 分析报告
## 执行日志
...（CLI 完整输出）...
## 关键指标
| 指标 | 值 |
...（自制率 / 外协占比表格）...

## 📥 报告下载
- 📄 Markdown：`/data/aps_plan_lixiang_l9_20260721.md`
- 📕 PDF：`/data/aps_plan_lixiang_l9_20260721.pdf`

<!-- REPORT_META
{"result": true, "md": "/data/aps_plan_lixiang_l9_20260721.md", "pdf": "/data/aps_plan_lixiang_l9_20260721.pdf"}
-->
```

> **说明**：LLM Agent 只看到干净的 Markdown，可以自由地呈现、总结、格式化。
> HTML 注释中的 JSON 由服务端 `_parse_tool_output` 自动提取，用于构造前端下载按钮。

若转换失败，检查 Chromium 依赖或手动执行补救命令：
```bash
python3 skills/capacity-analysis/scripts/md2pdf.py \
  data/aps_plan_<客户>_<日期>.md \
  data/aps_plan_<客户>_<日期>.pdf
```
