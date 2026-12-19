---
name: demand-forecast
description: >
  中长期需求预测技能 (APS 闭环第 1 环)。基于历史订单全量、季节数据、
  大客户锁单与改单记录，用时序模型 (Holt-Winters 指数平滑) 训练生成
  分品类中长期需求预判基线，并支持结合行业/客户信息做大模型二次修正。
  输出标准 JSON 产物供下游产能仿真技能消费。
license: MIT
argument-hint: '[客户标识/关键词 + 历史时间范围, 如 "座椅 2024-01至今 预测6个月"]'
user-invocable: true
disable-model-invocation: false
---

# 中长期需求预测技能

## 技能概述

APS 智能排产闭环的第 1 环。输入历史订单/季节/大客户锁单/改单记录，
输出**分品类中长期需求预判**。算法基线为 statsmodels 指数平滑，
数据不足时自动回退移动平均；随后由主 agent 结合行业趋势与客户锁单
信息做大模型二次修正，写回同一产物。

分层定位：本技能属 **L3 技能层**，仅编排取数 (L1 `aps_data_access`)、
引擎 (L2 `engine_forecast`)、契约写出 (L4 `aps_contract`)，不含 DB/算法细节。

## 适用场景

- 用户询问未来 N 个月分品类需求预测
- 需要为产能规划提供需求输入
- 大客户锁单/改单后重新评估需求走势
- 季节性品类的中长期备货预判

## 输入参数

| 参数 | 类型 | 必填 | 说明 | 示例 |
|------|------|------|------|------|
| customer | string | 是 | 客户标识或中文关键词 | `座椅` / `demo_seating` |
| start | string | 是 | 历史起始日期 | `2024-01-01` |
| end | string | 是 | 历史结束日期 | `2026-06-30` |
| horizon | int | 否 | 展望月数，默认用客户配置 | `6` |

## 数据来源 (L1 数仓表)

| 表名 | 用途 |
|------|------|
| `aps_sales_orders` | 历史订单全量 (含 product_category / order_date / order_qty / is_locked / big_customer) |
| `aps_order_changes` | 插单/改单记录 (改单对历史需求的修正) |

## 工作流程

### 步骤 1: 运行预测基线

```bash
python skills/demand-forecast/scripts/cli_forecast.py \
  --customer <客户> --start <YYYY-MM-DD> --end <YYYY-MM-DD> [--horizon N]
```

脚本自动：查 `APS_REGISTRY` 客户配置 → 读订单 → 时序预测 → 写出产物。
返回产物虚拟路径，形如 `/deepagent_plc/log/output/aps/forecast_<客户>_<日期>.json`。

### 步骤 2: 大模型二次修正 (可选但推荐)

读取产物中每个品类的 `forecast_values` 基线，结合以下信息判断是否修正：
- 行业趋势 (景气度、政策、上下游)
- 大客户锁单 (`locked_floor` 是确定性下限，预测不应低于它)
- 已知改单/新项目定点

将修正后的值写入品类的 `llm_adjustment`，理由写入 `llm_rationale`。

### 步骤 3: 交付

向用户汇总各品类预测总量、方法 (holt_winters / moving_average)、
锁单下限，并说明产物路径已就绪，可作为「产能负荷仿真」技能的输入。

## 产物契约

- 阶段码：`forecast`
- 路径：`log/output/aps/forecast_{customer}_{YYYYMMDD}.json`
- 结构：`{meta:{customer,stage,generated_at,upstream_ref,horizon}, payload:{categories[], summary}}`
- 下游：`capacity-simulation` 技能读取本产物做产能匹配。

## 预置脚本

| 脚本 | 功能 |
|------|------|
| `engine_forecast.py` | L2 纯算法：月度聚合 + 时序预测 (可 import) |
| `cli_forecast.py` | L3 编排入口：取数→引擎→写产物 |

---

## 📕 Markdown 转 PDF（供前端下载）

运行需求预测后，工具**自动**输出富文本 Markdown 报告（执行日志 + 各品类预测总量 + 预测方法 + 锁单下限等），并附加 JSON 下载元数据。

**工作流**：

1. 调用 `run_aps_stage(stage="forecast", customer="座椅", start="...", end="...")` 执行预测
2. 工具内部自动完成：CLI 执行 → 产物读取 → Markdown 报告生成 → MD→PDF 转换
3. 返回 **富文本 Markdown + JSON 元数据**：
   - 富文本部分包含完整的执行日志、品类预测表格、大模型修正说明等，LLM Agent 可直接呈现给用户
   - JSON 部分含 `md`/`pdf` 下载路径，服务端 `on_tool_end` 自动解析并构造 `/download` 链接
4. 前端同时展示**中间过程内容**和 **PDF 下载按钮**

### 返回结构示例

工具返回 **纯 Markdown 报告**，末尾以 HTML 注释嵌入 JSON 元数据（对 LLM 不可见）：

```
# APS 中长期需求预测 — 分析报告
## 执行日志
...（CLI 完整输出）...
## 关键指标
| 指标 | 值 |
...（各品类预测表格）...

## 📥 报告下载
- 📄 Markdown：`/data/aps_forecast_lixiang_l9_20260721.md`
- 📕 PDF：`/data/aps_forecast_lixiang_l9_20260721.pdf`

<!-- REPORT_META
{"result": true, "md": "/data/aps_forecast_lixiang_l9_20260721.md", "pdf": "/data/aps_forecast_lixiang_l9_20260721.pdf"}
-->
```

> **说明**：LLM Agent 只看到干净的 Markdown，可以自由地呈现、总结、格式化。
> HTML 注释中的 JSON 由服务端 `_parse_tool_output` 自动提取，用于构造前端下载按钮。

若转换失败，检查 Chromium 依赖或手动执行补救命令：
```bash
python3 skills/capacity-analysis/scripts/md2pdf.py \
  data/aps_forecast_<客户>_<日期>.md \
  data/aps_forecast_<客户>_<日期>.pdf
```
