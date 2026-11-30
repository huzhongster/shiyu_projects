---
name: fmg-mes-ops-board
description: 生产运营看板（计划达成 / 停机智能分析 / 改善建议）的口径与调用指引。当需要回答「计划完成得怎么样、欠产多少、哪个工位拖后腿、停机时间都花在哪、该先改哪一项、某个指标为什么算不出来」时使用。
agent_created: true
---

# 生产运营看板：计划达成 / 停机 / 改善建议

这是**纯指引技能**，没有脚本。数据已经由服务层算好，用工具取结论，**不要自己拼
SQL 重算** —— 分子分母都在 `services/plan_service.py` /
`services/downtime_insight_service.py` 里定死（生产日切分、区间并集去重、声明式
计划/非计划划分、定额分摊），自己写一遍必然和页面上的数字对不上。

## 三个工具

| 问题 | 工具 | 关键参数 |
|---|---|---|
| 计划达成、欠产、按期收尾、节拍、瓶颈、工单风险 | `plan_achievement_board` | `start` / `stop` / `station` / `plan_basis` / `anchor` |
| 停机时长花在哪、分档结构、计划 vs 非计划、帕累托 | `downtime_pareto` | `dimension` = `byCode` / `byGroup` / `byStation` / `bySeverity` / `byHour`，`top` |
| 该先改哪一项、预期能省多少 | `improvement_advice` | `severity` / `limit` |

对应的页面：

* `#/production/plan` —— 计划达成（KPI / 趋势 / 工位 / 瓶颈 / 风险 / 工单明细）
* `#/production/downtime` —— 停机智能分析（KPI / 趋势 / 分档 / 帕累托 / 工位 /
  重复故障 / 改善建议 / 门禁）
* 接口：`GET /api/v1/plan/board`、`/api/v1/plan/orders`、`/api/v1/downtime/board`、
  `/api/v1/downtime/events`、`/api/v1/downtime/advice`

## 计划达成口径（2026-11-30 更新）

1. **主 KPI 只算 Pack（`OrderType=4`）**。`Factory_WorkOrder` 混有电芯、模组 1P19S、
   模组 1P14S、Pack 四种数量单位，不能相加。工单抽屉可以展示全部类型，但页面的
   “计划达成率/欠产/趋势”只对 Pack 工单。
2. **分子是“已生产数”，不是“Pack 良品”**。优先 `Factory_WorkOrder.ProducedQty`；
   ERP 为 0 时回退对应 MES 源表记录数。`goodQty` 只对 Pack 工单有意义，模组/电芯
   返回 `null`，页面显示 `—`。
3. **工单类型与 MES 源**：
   - `1` 电芯 → `Module_CellIncomingData.work_order_no`
   - `2/3` 模组 → `Module_ModuleInfo.WorkOrderNo`
   - `4` Pack → `Pack_BatteryPackInfo.WorkOrderCode`
4. **工位表只统计 Pack 工单**，工位目录以 `conf/device_point_map.json` 为准（当前
   22 台设备 / 113 点位，其中 62 个可统计）；旧四工位是 mock 名称，不再使用。
5. **`PlanStation.ngRate` 为 `null`**：`Pack_RouteProcessLifeCycle.Result=2` 表示
   工步完成，不是 NG；没有业务质量判定时页面显示“无质量判定”，不要写 0% / 100%。
6. **报警源为空时欠产不可拆分**：`split.available=false`，停机/废品/物料三项为
   `null`，页面显示 `—`，不要当 0。

## 六条口径铁律

1. **时钟用 `anchor=auto`**。当前演示数据的业务时间冻结在 2026-11-28 17:58 左右，
   `anchor=now` 会把窗口推到一片空白。响应里 `anchor.is_stale` 为真时必须先告诉
   用户「数据滞后 N 小时」，再给结论。
2. **两个停机时长不能混用**。`unplannedSeconds` 是逐条累加（并行报警各算一次），
   `mergedUnplannedSeconds` 是区间并集（去重）。与 OEE、产能、损失包数对齐一律用
   后者；回答「停机多少小时」时把两个数都写出来并说明差别。
3. **计划 / 非计划是声明口径**，不是库里存的字段。`conf/downtime_classification.json`
   里 `planned` 列出的报警码算计划停机，其余算非计划。任何相关结论都要带上
   「声明口径，非实测」。
4. **算不出来的指标给「—」，不给近似值**。`gates` 里 `status=blocked` 的条目
   （设备健康评分、RUL、预警准确率、维修工单闭环率、工艺参数漂移）在本库没有任何
   可信数据源，工具输出的 `value` 恒为 `null`。**禁止**用其它字段凑一个代理指标，
   只回答「缺什么 + 怎么解锁」。
5. **工位级计划量是派生量**。库里只有 Pack 工单级计划量。`plan_basis=wo` 按
   「Pack 每包必过当前工位」摊（可与工单对账，默认）；`plan_basis=takt` 按工序定额
   秒数分摊。
   真实库工位集合已从旧四工位扩展到 **22 台 P 线设备**，定额相同或缺失时
   `gapComparable=false`、`gapQty=null`，差异列显示「—」。看到 `—` 不要解释成
   「差异为 0」。
6. **建议收益不能相加**。8 条规则的收益都按同一批停机秒数**分别**测算，换型与帕累托
   首位可能指向同一段停机。`summary.nettedNote` 说的就是这件事；最多用来判断量级
   和排序。

## 工位命名与方案文档的差异

页面和工作台用**库里的真实工位名**，当前目录是 22 台 P 线设备
（`P0010A` 壳体上线 … `P0310A` 整包下线），以 `conf/device_point_map.json`
和工具 `list_mes_devices` 为准。旧四工位 `C0200A / C0700A / C1100A / P0170A`
是 mock 时期的名字，**不要再写进回答**；方案文档里的叫法也可能与现场不同，
回答时以当前设备目录为准。

## 停机分类（报警码大类）

`MAN` 人员 / `MAC` 设备 / `MAT` 物料 / `MET` 方法 / `ENV` 环境 / `MEA` 计量 /
`PWR` 动力。改善动作按大类完全不同的方向走：`MAC` 查设备与备件，`MAT` 查齐套与
来料，`MET` 查 SOP 与参数，`MAN` 查培训与交接。不要把「等料」算到设备头上。

## 回答骨架

1. 先写锚点与窗口（含滞后提醒）。
2. 主 KPI 三到五条（达成率 / 欠产 / 停机时长 / 首要损失项）。
3. 分布与定位（哪个工位、哪个报警码、哪个时段）。
4. 动作建议（按 `improvement_advice` 的优先级，标注责任方）。
5. 最后一段写「算不出来的指标 + 缺什么」，而不是省略不提。
