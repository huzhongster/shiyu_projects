---
name: risk-patrol
description: >
  生产风险巡检的标准作业流程。覆盖 12 类经营指标的信号来源、判定阈值、
  等级划分、指纹去重规则与降级策略。适用于「主动巡检」「今天有什么风险」
  「为什么这个工单被标红」这类需要判断而非查询的请求。内含各指标的
  数据口径与常见误报原因，可避免把「计划内停机」误判成产能瓶颈。
allowed-tools: get_todo_signals list_overdue_work_orders list_shortage_materials get_defect_trend get_capacity_load get_andon_backlog
---

# 风险巡检技能

## 什么时候用

* 用户问「今天有什么风险」「有什么要处理的」；
* 后台巡检心跳触发；
* 某张工单/某个工序被标红，需要解释原因。

## 信号源与口径

12 类信号统一来自首页待办（`get_todo_signals`），口径必须一致，否则同一件事
在首页和 Agent 页面会显示不同的数字，管理者会立刻失去信任。

| key | 含义 | 口径 |
|---|---|---|
| `overdueWo` | 逾期未完工工单 | `plan_end_at < 今天 00:00` 且状态不在排除集 |
| `dueSoonWo` | 3 天内到期工单 | `plan_end_at ∈ [今天, 今天+4天)` |
| `dispatch` | 待派工任务 | `status ∈ (PENDING, READY)` |
| `approval` | 待审批报工 | `approve_status = PENDING` 且未冲销 |
| `pendingAudit` | 待审核单据 | 采购/销售/库存 `status = PENDING_AUDIT` |
| `overduePurchase` | 逾期采购行 | 交期已过且 `qty - received - closed > 0` |
| `overdueDelivery` | 逾期未发货 | 交货日已过且仍有未发数量 |
| `stockAlert` | 库存预警 | `InventoryAlert.status = OPEN` |
| `defect` | 待处理不良 | `DefectRecord.status ∈ (OPEN, HANDLING)` |
| `rework` | 未完成返工 | `ReworkOrder.status ∈ (PENDING, IN_PROGRESS)` |
| `device` | 设备保养到期 | `next_maintenance_date <= 今天` 且未停用 |
| `andon` | 安灯超时未响应 | `acked_at IS NULL` 且 `response_due_at < now()` |

## 定级规则

等级由**确定性公式**给出，模型不参与，这样预警才可解释、可单测：

```
score = 等级基础分 + min(条数, 10) * 2 + min(逾期天数, 10) * 3
level = HIGH  if score >= 70
        MEDIUM if score >= 45
        LOW   otherwise
```

基础分：`danger 62 / warn 40 / info 20`。

## 指纹与去重

`findingKey = <CATEGORY>:<entityType>:<entityId>`。

* 同一天内同一 key 只留一条（数据库唯一索引 `uq_agent_finding_key` 兜底）；
* 第二天再次命中会新开一条 —— 这是**故意的**，「连续 5 天未处理」是有价值的信息，
  不能被去重吃掉；
* 不要用「标题」做 key。标题会随数值变化（「逾期 3 天」→「逾期 4 天」），
  用它当 key 会导致每天新增一条本该是同一件事的记录。

## 常见误报（必须先排除）

1. **计划内停机**：设备状态为 `MAINTENANCE` 且当天有保养计划 → 不是产能瓶颈。
2. **试制/返工单**：`work_order.type = TRIAL` 的逾期不计入 `overdueWo` 等级。
3. **已审批未同步**：报工已批但产量聚合还没跑 → 先看 `trend` 的 `asOf` 时间戳。
4. **跨天报工**：夜班报工落在次日 00:00 之后，看板上会显示成「今天没产量」。
   判断产能时按 `report_date` 而非 `created_at`。

## 降级策略

大模型不可用时，巡检**照常产出** finding（规则部分完全确定），只是把 `detail`
换成模板文案、`level` 由公式给出，`agent_run.status = DEGRADED`。
不要因为 LLM 挂了就不巡检 —— 预警的价值在于及时发现，不在于文笔。
