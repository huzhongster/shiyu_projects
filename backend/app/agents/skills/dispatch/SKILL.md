---
name: dispatch
description: >
  派工推荐的标准打法。说明候选人的确定性打分公式（技能/负载/交期/设备四项加权），
  什么情况下必须硬过滤候选人，以及如何把分数翻译成人能看懂的推荐理由。
  适用于「这批任务派给谁」「谁有空」「为什么推荐他」这类请求。内含
  员工技能矩阵与在岗状态的判定口径，避免把请假的人排进候选。
allowed-tools: list_pending_tasks list_task_candidates get_employee_workload get_device_occupancy apply_dispatch_plan
---

# 派工技能

## 什么时候用

* 用户问「这批任务派给谁」；
* 班组长打开待派工列表，希望一键得到方案；
* 用户质疑「为什么推荐他」。

## 打分公式（确定性，模型不得修改）

```
score = 100 * (
    0.35 * skill_score
  + 0.25 * load_score
  + 0.25 * urgency_score
  + 0.15 * device_score
)
```

### skill_score

```
level_ok  = employee_skill.level >= process.required_level
skill_score = (level / 5) * 0.7 + (efficiency / 1.5) * 0.3
```

`level_ok = false` 时**直接进黑名单**，分数归零，不参与排序。
技能等级来自 `employee_skill`（人工维护 + 报工反推），不来自岗位名。

### load_score

```
load_score = max(0, 1 - todayTaskCount / capacityPerDay)
capacityPerDay 缺省 5 单/人/天
```

`todayTaskCount` 含「已派未开工」的任务 —— 只算已开工会低估负载，
导致同一个人被反复派活。

### urgency_score

```
slackHours = task.due_at - now()
urgency_score = 1.0                          if slackHours <= 8
                0.7 - (slackHours - 8) / 100  if 8 < slackHours <= 72
                0.0                          otherwise  (但下限 0.1)
```

### device_score

```
device_score = 1 - device.utilization   (0~1，占用越高分越低)
```

工序与设备由 `process.device_id` 关联；无设备要求的工序该项取 0.5（中性）。

## 在岗状态判定（没有考勤表时的代理口径）

```
在岗 = employee.status = ACTIVE
      且 今日无「请假/停工」的安灯记录
      且 最近 24 小时内有过报工或派工记录
```

三者任一条不满足，**降权但不排除**（`load_score` 乘 0.5），并在理由里写出来。
真正排除只有两种情况：`status != ACTIVE`，或技能等级不够。

## 推荐理由怎么写

理由必须是**可核对的事实**，每条不超过 25 字：

| 好 | 坏 |
|---|---|
| 「技能精通（L3），该工序历史 42 次报工」 | 「他很熟练」 |
| 「今日仅 2 单，剩余产能充足」 | 「他比较闲」 |
| 「本周已累计加班 9 小时」 | 「他可能累了」 |
| 「设备 CNC-03 当前占用 40%」 | 「设备情况良好」 |

## 副作用提醒（`cautions`）

主动写出采纳方案后可能的问题：

* 某人本周加班已超 40 小时；
* 该设备待保养（`next_maintenance_date` 已到）；
* 采纳后会挤掉另一张更紧急的单；
* 该员工技能等级刚好够，历史不良率偏高。

## 无候选人的情况

不要硬凑。写清楚缺什么：

```json
{"taskId": 88, "reason": "NO_QUALIFIED_EMPLOYEE",
 "detail": "该工序要求 L3 以上，当前只有 2 人达标且均在满负荷"}
```

## 落库边界

你**只能产出建议**。采纳必须由人点确认，之后走 `apply_dispatch_plan`，
该工具会校验：

1. 任务仍是 `PENDING` / `READY`（被别人抢先派了就跳过）；
2. 员工技能仍达标；
3. 幂等键 `suggestionId` 未被使用过（防连点两次）。

任何一条不满足就返回冲突原因，不要重试。
