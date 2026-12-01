---
name: morning-brief
description: >
  晨会材料的结构化生成规范。定义「昨日达成 / 今日重点 / 风险清单 / 待决策」
  四段式的字段、口径与写作口吻，并给出打印与投屏两种输出要求。
  适用于「生成晨会材料」「昨天干得怎么样」「给班组开个短会」这类请求。
  内含数字口径的统一来源，避免晨会数据与看板数据打架。
allowed-tools: get_home_overview get_todo_signals get_trend_summary get_briefing_snapshot
---

# 晨会简报技能

## 什么时候用

* 早上 8 点前后，管理者要开晨会；
* 用户说「给我一份今天的晨会材料」「昨天完成得怎么样」。

## 数据口径（唯一事实来源）

| 指标 | 来源 | 口径 |
|---|---|---|
| 产量 | `get_home_overview.production` | 已审批报工的 `good_qty` 之和 |
| 达成率 | `production.reportQty / planQty` | 分母是当日计划量，不是月计划 |
| 不良率 | `quality.defectRate` | `defect_qty / (good_qty + defect_qty)` |
| 准时交付率 | `sales.onTimeRate` | 已发货且未逾期的订单数 / 应交付订单数 |
| 逾期工单 | `get_todo_signals.overdueWo` | 见 risk-patrol 技能的口径表 |

**不要自己算**。所有比率都从工具返回里取，工具没给就写 `null`。

## 四段式结构

### 1. 昨日达成（`yesterday`）

* 产量：值 + 单位 + 环比（`deltaPct`）
* 质量：不良率 + 环比百分点（`deltaPp`，注意是**百分点**不是百分比）
* 交付：准时率 + 逾期单数
* 亮点：1~3 条做得好的事。没有就空数组，**不要硬夸**。

### 2. 今日重点（`todayFocus`）

最多 5 条，每条必须包含：`title` / `why` / `owner` / `due`。

挑选原则（按优先级）：

1. 今天到期的工单与任务；
2. 昨天没完成、今天必须补上的；
3. HIGH 等级的风险；
4. 需要跨部门协调的（采购到货、外协回厂）。

「继续关注 XX」不是重点，是背景音。写不出具体的 `owner` 和 `due` 的条目删掉。

### 3. 风险清单（`risks`）

直接引用 `get_todo_signals` 里 `priority >= 60` 的条目，`link` 用工具返回的深链，
不要自己拼 URL。

### 4. 待决策（`decisions`）

需要**会上拍板**的事，与「需要人干活」区分开：

* 待决策：「A 客户的单要不要插队」
* 不是待决策：「张三今天去补 CNC-02 的活」

每条给 2~3 个选项 + 推荐项及理由。

## 写作口吻

* `narrative` 是**要念出来**的，3~5 句，口语，不要书面语。
* 数字后面带单位。「涨了 12%」比「增长显著」有用一百倍。
* 不要用「综上所述」「特此汇报」「持续赋能」这类词。
* 观众是 `team` 时省略 `decisions` 段，`todayFocus` 压到 3 条。

## 输出与投屏

* 打印：`yesterday` 用表格，`todayFocus` 用编号列表，`narrative` 放在最前面当摘要；
* 投屏：只显示 `headline` + `todayFocus` + `risks`，字号加大，其余折叠。

## 降级策略

大模型不可用时，直接返回 `AiBriefingService` 的规则模板输出（已有实现），
并把 `degraded` 置 1。规则模板已包含 headline / narrative / risks / actions，
足以支撑一次晨会，不要让页面白屏。
