---
name: dynamic-reschedule
description: >
  动态滚动重排技能 (APS 闭环第 5 环)。基于插单改单记录、生产异常、计划执行
  偏差，对突发扰动场景做仿真推演，以整体损失最小为目标重排，多轮迭代滚动更新
  日/周计划。消费计划产物与产能产物，输出重排产物，并可回流触发新一轮计划优化，
  形成闭环。
license: MIT
argument-hint: '[客户标识/关键词 + 扰动检索范围, 如 "座椅 重排 本周"]'
user-invocable: true
disable-model-invocation: false
---

# 动态滚动重排技能

## 技能概述

APS 智能排产闭环的第 5 环，负责闭环回流。当发生插单/改单/生产异常/
执行偏差等扰动时，对基准计划做扰动仿真，以「延期损失 + 外协成本」最小
为目标重排，输出滚动更新后的日/周计划，并量化本轮相对基准的偏差与损失。

分层定位：**L3 技能层**，编排取数 (L1)、引擎 (L2 `engine_reschedule`)、
契约读写 (L4)。重排结果可作为下一轮 `plan-optimization` 的输入，闭合环路。

## 适用场景

- 插单/改单后快速重排
- 产线异常导致产能骤减时的应急重排
- 按执行偏差滚动更新日/周计划
- 评估扰动带来的损失

## 输入参数

| 参数 | 类型 | 必填 | 说明 | 示例 |
|------|------|------|------|------|
| customer | string | 是 | 客户标识或中文关键词 | `座椅` |
| start | string | 是 | 扰动检索起始 | `2026-07-01` |
| end | string | 是 | 扰动检索结束 | `2026-07-11` |
| max-iters | int | 否 | 最大迭代轮数，默认 3 | `3` |

## 上游依赖

必须先运行 `plan-optimization` (基准计划) 与 `capacity-simulation` (产能)。

## 数据来源 (L1 数仓表)

| 表名 | 用途 |
|------|------|
| `aps_order_changes` | 插单/改单记录 |
| `aps_anomaly_history` | 生产异常 (折算产能扣减) |
| `aps_execution_deviation` | 计划执行偏差 (已完成量滚动扣除) |

## 工作流程

### 步骤 1: 运行重排

```bash
python skills/dynamic-reschedule/scripts/cli_reschedule.py \
  --customer <客户> --start <YYYY-MM-DD> --end <YYYY-MM-DD>
```

脚本自动：读客户配置+权重 → 读基准计划+产能 → 读扰动 →
扰动仿真 + 损失最小重排 → 写重排产物。

### 步骤 2: 多轮迭代与闭环

- 单次调用为一轮贪心重排；主 agent 可依据 `loss` 指标多轮迭代调用直至收敛。
- 若扰动过大，建议以重排结果为输入重新触发 `plan-optimization`，闭合排产环路。

## 产物契约

- 阶段码：`reschedule`
- 路径：`log/output/aps/reschedule_{customer}_{YYYYMMDD}.json`
- upstream_ref：指向 `plan_...json` 与 `capacity_load_...json`
- 结构：`payload:{new_plan[], deviations, loss, summary}`
- 闭环：可回流至 `plan-optimization` 触发新一轮全局优化。

## 预置脚本

| 脚本 | 功能 |
|------|------|
| `engine_reschedule.py` | L2 纯算法：扰动建模 + 损失最小重排 (可 import) |
| `cli_reschedule.py` | L3 编排入口 |

---

## 📕 Markdown 转 PDF（供前端下载）

运行重排后，工具**自动**输出富文本 Markdown 报告（执行日志 + 关键指标 + 扰动统计 + 损失评估 + 重排计划概览），并附加 JSON 下载元数据。

**工作流**：

1. 调用 `run_aps_stage(stage="reschedule", customer="座椅", start="...", end="...")` 执行重排
2. 工具内部自动完成：CLI 执行 → 产物读取 → Markdown 报告生成 → MD→PDF 转换
3. 返回 **富文本 Markdown + JSON 元数据**：
   - 富文本部分包含完整的执行日志、指标表格、计划概览，LLM Agent 可直接呈现给用户
   - JSON 部分含 `md`/`pdf` 下载路径，服务端 `on_tool_end` 自动解析并构造 `/download` 链接
4. 前端同时展示**中间过程内容**和 **PDF 下载按钮**

### 返回结构示例

工具返回 **纯 Markdown 报告**，末尾以 HTML 注释嵌入 JSON 元数据（对 LLM 不可见）：

```
# APS 动态重排 — 分析报告
## 执行日志
...（CLI 完整输出）...
## 关键指标
| 指标 | 值 |
...（表格）...

## 📥 报告下载
- 📄 Markdown：`/data/aps_reschedule_lixiang_l9_20260721.md`
- 📕 PDF：`/data/aps_reschedule_lixiang_l9_20260721.pdf`

<!-- REPORT_META
{"result": true, "md": "/data/aps_reschedule_lixiang_l9_20260721.md", "pdf": "/data/aps_reschedule_lixiang_l9_20260721.pdf"}
-->
```

> **说明**：LLM Agent 只看到干净的 Markdown，可以自由地呈现、总结、格式化。
> HTML 注释中的 JSON 由服务端 `_parse_tool_output` 自动提取，用于构造前端下载按钮。

### Markdown 转 PDF 流程

1. 从产物 JSON（`log/output/aps/reschedule_*.json`）提取关键指标、扰动统计、损失评估、重排计划概览
2. 组合为结构化 Markdown 报告（含表格）
3. 调用共享 `md2pdf.py`（增强版：Mermaid.js 渲染 + 优先级样式 + A4 PDF）

### 多轮迭代提示

若需多轮迭代直至收敛，每轮调用 `run_aps_stage` 都会生成独立的
Markdown + PDF 报告，最后一轮的 PDF 即为最终结果。

若转换失败，检查 Chromium 依赖或手动执行补救命令：
```bash
python3 skills/capacity-analysis/scripts/md2pdf.py \
  data/aps_reschedule_<客户>_<日期>.md \
  data/aps_reschedule_<客户>_<日期>.pdf
```
