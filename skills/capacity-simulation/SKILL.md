---
name: capacity-simulation
description: >
  产能负荷仿真技能 (APS 闭环第 2 环)。基于产线设备 (产能/稼动/维保/节拍)、
  工时、人力、工装、试验塔、外协产能，构建全工厂资源数字化模型 (资源池建模)，
  结合需求预测计算各时段资源负载率并识别瓶颈资源，给出外协缓解建议。
  消费需求预测产物，输出产能负荷产物供计划优化技能使用。
license: MIT
argument-hint: '[客户标识/关键词, 如 "座椅 产能仿真"]'
user-invocable: true
disable-model-invocation: false
---

# 产能负荷仿真技能

## 技能概述

APS 智能排产闭环的第 2 环。把产线/人力/工装/试验塔/外协等异构资源折算为
按品类的月度可用产能 (资源池建模)，结合上游需求预测计算负载率，
识别负载率超阈值的瓶颈资源，并量化缺口与外协缓解量。

分层定位：**L3 技能层**，编排取数 (L1)、引擎 (L2 `engine_capacity`)、
契约读写 (L4)。区别于现有 `capacity-analysis` (OEE 历史分析)：本技能面向
**未来产能与需求匹配**，是排产闭环的一环。

## 适用场景

- 评估未来需求下各品类产能是否够用
- 识别瓶颈产线/试验塔
- 判断需要多少外协产能缓解
- 为计划优化提供产能约束输入

## 输入参数

| 参数 | 类型 | 必填 | 说明 | 示例 |
|------|------|------|------|------|
| customer | string | 是 | 客户标识或中文关键词 | `座椅` |
| threshold | float | 否 | 瓶颈负载率阈值，默认 0.85 | `0.9` |

## 上游依赖

必须先运行 `demand-forecast` 技能生成需求预测产物：
`log/output/aps/forecast_{customer}_{YYYYMMDD}.json`。

## 数据来源 (L1 数仓表)

| 表名 | 用途 |
|------|------|
| `aps_line_resources` | 产线设备：额定产能 / 稼动率 / 节拍 / 维保窗口 |
| `aps_labor` | 工时/人力可用量 |
| `aps_tooling` | 工装可用状态 |
| `aps_test_tower` | 试验塔日产能 (常见瓶颈) |
| `aps_outsourcing` | 外协月产能 / 交期 / 单价 |

## 工作流程

### 步骤 1: 运行产能仿真

```bash
python skills/capacity-simulation/scripts/cli_capacity.py \
  --customer <客户> [--threshold 0.85]
```

脚本自动：读客户配置 → 读上游需求预测 → 读资源 → 资源池建模 + 负载计算 → 写产物。

### 步骤 2: 解读瓶颈

产物 `payload.bottlenecks` 列出每个瓶颈品类的负载率、月缺口、原因
(产线不足 / 试验塔瓶颈)、建议外协量。向用户汇总瓶颈清单与缓解方案。

## 产物契约

- 阶段码：`capacity_load`
- 路径：`log/output/aps/capacity_load_{customer}_{YYYYMMDD}.json`
- upstream_ref：指向 `forecast_{customer}_{YYYYMMDD}.json`
- 结构：`payload:{loads[], bottlenecks[], resource_pool, summary}`
- 下游：`plan-optimization` 技能读取本产物作为产能约束。

## 预置脚本

| 脚本 | 功能 |
|------|------|
| `engine_capacity.py` | L2 纯算法：资源池建模 + 负载计算 + 瓶颈识别 (可 import) |
| `cli_capacity.py` | L3 编排入口 |

---

## 📕 Markdown 转 PDF（供前端下载）

运产能仿真后，工具**自动**输出富文本 Markdown 报告（执行日志 + 瓶颈清单 + 负载率 + 资源池概览等），并附加 JSON 下载元数据。

**工作流**：

1. 调用 `run_aps_stage(stage="capacity_load", customer="座椅")` 执行产能仿真
2. 工具内部自动完成：CLI 执行 → 产物读取 → Markdown 报告生成 → MD→PDF 转换
3. 返回 **富文本 Markdown + JSON 元数据**：
   - 富文本部分包含完整的执行日志、瓶颈清单表格、负载率分析等，LLM Agent 可直接呈现给用户
   - JSON 部分含 `md`/`pdf` 下载路径，服务端 `on_tool_end` 自动解析并构造 `/download` 链接
4. 前端同时展示**中间过程内容**和 **PDF 下载按钮**

### 返回结构示例

工具返回 **纯 Markdown 报告**，末尾以 HTML 注释嵌入 JSON 元数据（对 LLM 不可见）：

```
# APS 产能负荷仿真 — 分析报告
## 执行日志
...（CLI 完整输出）...
## 关键指标
| 指标 | 值 |
...（瓶颈清单 / 负载率表格）...

## 📥 报告下载
- 📄 Markdown：`/data/aps_capacity_load_lixiang_l9_20260721.md`
- 📕 PDF：`/data/aps_capacity_load_lixiang_l9_20260721.pdf`

<!-- REPORT_META
{"result": true, "md": "/data/aps_capacity_load_lixiang_l9_20260721.md", "pdf": "/data/aps_capacity_load_lixiang_l9_20260721.pdf"}
-->
```

> **说明**：LLM Agent 只看到干净的 Markdown，可以自由地呈现、总结、格式化。
> HTML 注释中的 JSON 由服务端 `_parse_tool_output` 自动提取，用于构造前端下载按钮。

若转换失败，检查 Chromium 依赖或手动执行补救命令：
```bash
python3 skills/capacity-analysis/scripts/md2pdf.py \
  data/aps_capacity_load_<客户>_<日期>.md \
  data/aps_capacity_load_<客户>_<日期>.pdf
```
