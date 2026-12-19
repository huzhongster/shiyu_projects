---
name: plan-risk-check
description: >
  计划冲突风险检测技能 (APS 闭环第 4 环)。基于历史异常、延期记录、物料齐套、
  资源占用，校验生产计划的资源/物料/交期冲突，量化延期与成本损失风险等级
  (低/中/高/严重)，并基于历史案例相似度推理给出整改方案参考。
  消费计划产物，输出风险产物供决策与动态重排使用。
license: MIT
argument-hint: '[客户标识/关键词 + 历史案例范围, 如 "座椅 风险校验"]'
user-invocable: true
disable-model-invocation: false
---

# 计划冲突风险检测技能

## 技能概述

APS 智能排产闭环的第 4 环。对计划优化产出的生产计划做三类冲突校验
(物料/资源/交期)，量化风险等级，并与历史异常/延期案例做相似度匹配，
返回最相似案例及其整改措施作为参考锚点。主 agent 可据此用 LLM 深化
整改建议。

分层定位：**L3 技能层**，编排取数 (L1)、引擎 (L2 `engine_risk`)、
契约读写 (L4)。

## 适用场景

- 计划下发前的风险体检
- 识别物料缺口 / 产能超载 / 高外协交期风险
- 参考历史案例给整改建议
- 为动态重排提供风险清单

## 输入参数

| 参数 | 类型 | 必填 | 说明 | 示例 |
|------|------|------|------|------|
| customer | string | 是 | 客户标识或中文关键词 | `座椅` |
| start | string | 是 | 历史案例检索起始 | `2026-01-01` |
| end | string | 是 | 历史案例检索结束 | `2026-07-11` |

## 上游依赖

必须先运行 `plan-optimization` (计划产物) 与 `capacity-simulation` (产能产物)。

## 数据来源 (L1 数仓表)

| 表名 | 用途 |
|------|------|
| `aps_bom` / `aps_inventory` / `aps_material_intransit` | 物料齐套校验 |
| `aps_anomaly_history` | 历史异常案例推理 |
| `aps_delay_records` | 延期记录案例推理 |

## 校验维度与风险等级

| 冲突类型 | 判据 |
|---------|------|
| 物料冲突 | 计划自制量 > 物料可投产上限 |
| 资源冲突 | 品类自制总量 > 产线产能 |
| 交期冲突 | 外协占比 ≥ 50% |

风险等级按缺口/影响比例映射：低 (≤5%) / 中 (≤15%) / 高 (≤30%) / 严重 (>30%)。

## 工作流程

### 步骤 1: 运行风险检测

```bash
python skills/plan-risk-check/scripts/cli_risk.py \
  --customer <客户> --start <YYYY-MM-DD> --end <YYYY-MM-DD>
```

### 步骤 2: 解读与整改

产物 `payload.risks` 列出每条风险的类型/等级/缺口/相似历史案例；
`summary.max_level` 为整体最高风险等级。主 agent 结合 `cases` 中的
历史 resolution，用 LLM 生成针对性整改方案。

## 产物契约

- 阶段码：`risk`
- 路径：`log/output/aps/risk_{customer}_{YYYYMMDD}.json`
- upstream_ref：指向 `plan_...json` 与 `capacity_load_...json`
- 结构：`payload:{risks[], summary:{by_type,by_level,max_level}}`
- 下游：`dynamic-reschedule` 可参考风险清单做重排。

## 预置脚本

| 脚本 | 功能 |
|------|------|
| `engine_risk.py` | L2 纯算法：冲突校验 + 风险量化 + 案例推理 (可 import) |
| `cli_risk.py` | L3 编排入口 |

---

## 📕 Markdown 转 PDF（供前端下载）

运行风险校验后，工具**自动**输出富文本 Markdown 报告（执行日志 + 风险清单 + 最高风险等级 + 历史案例锚点等），并附加 JSON 下载元数据。

**工作流**：

1. 调用 `run_aps_stage(stage="risk", customer="座椅", start="...", end="...")` 执行校验
2. 工具内部自动完成：CLI 执行 → 产物读取 → Markdown 报告生成 → MD→PDF 转换
3. 返回 **富文本 Markdown + JSON 元数据**：
   - 富文本部分包含完整的执行日志、风险清单表格（类型/等级/缺口）、历史案例等，LLM Agent 可直接呈现给用户
   - JSON 部分含 `md`/`pdf` 下载路径，服务端 `on_tool_end` 自动解析并构造 `/download` 链接
4. 前端同时展示**中间过程内容**和 **PDF 下载按钮**

### 返回结构示例

工具返回 **纯 Markdown 报告**，末尾以 HTML 注释嵌入 JSON 元数据（对 LLM 不可见）：

```
# APS 计划风险校验 — 分析报告
## 执行日志
...（CLI 完整输出）...
## 关键指标
| 指标 | 值 |
...（风险清单表格）...

## 📥 报告下载
- 📄 Markdown：`/data/aps_risk_lixiang_l9_20260721.md`
- 📕 PDF：`/data/aps_risk_lixiang_l9_20260721.pdf`

<!-- REPORT_META
{"result": true, "md": "/data/aps_risk_lixiang_l9_20260721.md", "pdf": "/data/aps_risk_lixiang_l9_20260721.pdf"}
-->
```

> **说明**：LLM Agent 只看到干净的 Markdown，可以自由地呈现、总结、格式化。
> HTML 注释中的 JSON 由服务端 `_parse_tool_output` 自动提取，用于构造前端下载按钮。

若转换失败，检查 Chromium 依赖或手动执行补救命令：
```bash
python3 skills/capacity-analysis/scripts/md2pdf.py \
  data/aps_risk_<客户>_<日期>.md \
  data/aps_risk_<客户>_<日期>.pdf
```
