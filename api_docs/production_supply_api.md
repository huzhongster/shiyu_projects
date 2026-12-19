# 生产制造管理 + 供应链管理 + 追溯管理 API 文档

> 后端接口实现文档（不含前端页面）。服务：`deepagent_plc/server.py`（FastAPI，端口 8000）。
> 数据层：新增 `production_scm` 13 张独立表 + InfluxDB `scm_events` bucket；
> 现有框架、现有数据库表、现有数据产线均未改动。

## 0. 数据产生 / 存储方式总览

| 数据域 | 产生方式 | 存储位置 |
|---|---|---|
| 生产工单 / 排程 | 灌数脚本 `tools/scm_seed_data.py`（自 APS 销售订单派生）+ API 增改 | `prod_order` / `prod_schedule`（新表） |
| 人员 / 排班 / 维保 / ECN | 灌数脚本内置模板 + API 增改 + MQTT 流（ECN） | `employee` / `shift_roster` / `equip_maintain` / `ecn_change` / `ecn_impact`（新表） |
| 物料流转 / 产线监控 | 实时计算（InfluxDB → SeatStatsCalculator），不落库 | `seat_line_data` / `seat_rail_line_data`（现有 bucket，只读） |
| 需求预测 | `GET /api/supply/forecast` 实时算（不落库）；每日 02:30 调度器跑批落库 | `forecast_result`（新表） |
| 采购单 / 供应商评分 | 灌数脚本派生 + API 增改 + MQTT 流（`scm_line/#` 消费） | `purchase_order` / `supplier` / `supplier_score`（新表） |
| 交付风险 | 调度器每 10 分钟快照巡检 + 灌数脚本首灌 | `delivery_risk`（新表） |
| 供应链事件流 | MQTT producer（`mqtt_project/producer_scm/`）→ consumer（`mqtt_project/consumer_scm/`） | `scm_event_log`（新表）+ InfluxDB `scm_events`（新 bucket） |
| 追溯轨迹 | 按 ST90 `serial_number` Tag → 同一 slot 时间戳动态推导，不落库 | `seat_rail_line_data`（现有 bucket，只读） |

## 1. 定时任务（tools/scm_scheduler.py）

| 任务 | 触发 | 说明 |
|---|---|---|
| 需求预测重算 | 每日 02:30 | `fetch_sales_orders`(365d) → `forecast_demand` → 写 `forecast_result`（保留历史批次） |
| 交付风险巡检 | 每 10 分钟 | 按剩余天数规则（≤7 高 / ≤14 中 / 其余低，锁单加权）→ 快照式刷新 `delivery_risk` |

- 环境变量门控：`SCM_MONITOR_ENABLED=1` 启用（默认关闭）；`SCM_JOB_MAX_WORKERS`（默认 2）；`SCM_DEFAULT_CUSTOMER`（默认 `lixiang_l9`）。
- 手动触发：`python tools/scm_scheduler.py forecast_recalc` / `python tools/scm_scheduler.py delivery_risk`。

## 2. MQTT 事件模拟流

- 生产者：`python mqtt_project/producer_scm/scm_producer.py [--once] [--interval 30]`
  主题 `scm_line/{domain}/{event_type}`：
  `inventory/stock_level`、`logistics/arrival`、`purchase/order_status`、`supplier/score`、`ecn/issued`
- 消费者：`python mqtt_project/consumer_scm/scm_consumer.py`
  订阅 `scm_line/#` → 全部事件写 `scm_events`（InfluxDB，自动建 bucket）+ `scm_event_log`；
  业务联动（只写新表）：`purchase/order_status` → `purchase_order` 新建/更新；
  `supplier/score` → `supplier_score` 插入；`ecn/issued` → `ecn_change` 登记。

## 3. 灌数脚本

```bash
cd deepagent_plc
python tools/scm_seed_data.py               # 幂等：13 张新表为空才灌
python tools/scm_seed_data.py --force       # 清空新表后重灌
python tools/scm_seed_data.py --customer lixiang_l9 --horizon 6
```

---

## 4. 生产制造管理 `/api/production`

### 4.1 生产计划（工单 + 排程）

| 方法 | 路径 | 说明 | 参数 |
|---|---|---|---|
| GET | `/orders` | 工单列表（分页） | `status` planned/released/in_progress/completed/cancelled；`line_id`；`keyword`；`page`；`page_size` |
| GET | `/orders/gantt` | 工单×工序甘特图 | `start` `end`（YYYY-MM-DD） |
| GET | `/orders/{order_no}` | 工单详情（含排程） | — |
| POST | `/orders` | 新建工单 | body：`order_no` 必填，可选 `schedules` |
| PATCH | `/orders/{order_no}/status` | 状态流转 | `status` 必填；`actual_qty` 可选 |
| PUT | `/orders/{order_no}/schedules` | 整体替换工序排程 | body：`schedules` 列表必填 |

```bash
curl "http://localhost:8000/api/production/orders?status=in_progress&page=1&page_size=10"
curl -X POST http://localhost:8000/api/production/orders \
  -H "Content-Type: application/json" \
  -d '{"order_no":"MO-20260801-001","product_category":"主驾驶座椅","qty":200,"status":"released"}'
curl -X PATCH "http://localhost:8000/api/production/orders/MO-20260801-001/status?status=in_progress"
```

### 4.2 人员管理

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/personnel` | 人员列表（`team`/`keyword`/分页） |
| GET | `/personnel/{emp_no}` | 人员详情 |
| POST | `/personnel` | 新建人员（`emp_no`/`name` 必填） |
| GET | `/rosters` | 班组排班（`shift_date`/`line_id`/`shift`） |
| POST | `/rosters` | 新增排班（`shift_date`/`emp_no` 必填） |

### 4.3 设备管理（保养/维修日历）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/maintenance` | 保养/维修列表（`equip_code`/`status`/分页） |
| POST | `/maintenance` | 新建计划（`equip_code`/`plan_date` 必填） |
| PATCH | `/maintenance/{record_id}/complete` | 标记完成（无记录 → 404） |

### 4.4 变更管理★（ECN）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/ecn` | 变更单列表（`status` draft/review/approved/rejected/implemented；`ecn_type` 工艺/设计/物料） |
| GET | `/ecn/{ecn_no}` | 详情（含影响面 impacts） |
| POST | `/ecn` | 新建（`ecn_no`/`ecn_type` 必填，可带 `impacts`） |
| PATCH | `/ecn/{ecn_no}/status` | 审批流转（`status` 必填，`approved_by` 可选） |

### 4.5 物料流转 / 产线监控（InfluxDB 实时）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/material-flow` | 整线总览（工位产出/WIP/状态/当日产量），`line`=seat_line/seat_rail，`lookback`=1h/24h/7d |
| GET | `/line-status` | 轻量状态速览（大屏轮询用） |
| GET | `/line-config` | 拓扑 `_meta`（节拍/目标产量）+ bucket 配置 |

```bash
curl "http://localhost:8000/api/production/material-flow?line=seat_rail&lookback=24h"
curl "http://localhost:8000/api/production/line-status?line=seat_rail"
```

---

## 5. 供应链管理 `/api/supply`

### 5.1 需求预测

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/forecast` | 实时计算（不落库），`customer`/`horizon`(1-12)/`months`(3-36) |
| GET | `/forecast/results` | 最近一次跑批落库结果（`customer`/`limit`） |

```bash
curl "http://localhost:8000/api/supply/forecast?customer=lixiang_l9&horizon=6"
```

### 5.2 采购管理

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/purchase-orders` | 列表（`status`/`supplier`/`keyword`/分页） |
| GET | `/purchase-orders/{po_number}` | 详情 |
| POST | `/purchase-orders` | 新建（`po_number` 必填） |
| PATCH | `/purchase-orders/{po_number}` | 更新状态/到货（`status`/`received_qty`/`actual_arrival`/`order_qty`/`expected_arrival`/`remark`） |

### 5.3 供应商管理

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/suppliers` | 列表（含最近评分） |
| GET | `/suppliers/{supplier_code}` | 详情（含评分历史） |
| POST | `/suppliers` | 新建（`supplier_code`/`name` 必填） |
| POST | `/suppliers/scores` | 录入评分（`supplier_code`/`evaluated_at` 必填） |

### 5.4 交付风险

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/delivery-risks` | 风险清单（`risk_level` high/medium/low；`latest_only`；`limit`），返回含 Counter 汇总 |

### 5.5 APS 数仓只读（库存/物流/外协/订单）

| 路径 | 说明 | 路径 | 说明 |
|---|---|---|---|
| GET `/inventory` | 库存清单 | GET `/line-resources` | 产线资源 |
| GET `/intransit` | 在途物料 | GET `/orders` | 销售订单（start/end） |
| GET `/outsourcing` | 外协任务 | GET `/order-changes` | 订单变更 |
| GET `/bom` | 物料清单 | GET `/anomalies` | 历史异常 |
| GET `/motor-noise-test` | 电机噪音检测 | | |

> 以上接口 APS 数仓不可用时返回空列表，不报 500。

### 5.6 不良品分析★ / 质量检测★

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/defect-pareto` | `alarm_pareto`（spc_alarm_events 按 alarm_type 聚合）+ `station_ng_pareto`（InfluxDB 各检测工位最新 ng 计数），`line`/`days` |

### 5.7 事件日志 + 总览

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/events` | MQTT 事件日志（`domain`/`event_key`/`limit`） |
| GET | `/overview` | 大屏聚合：采购状态分布 / 交付风险 / 供应商数 / 预测总量 / 库存 / 在途 |

```bash
curl "http://localhost:8000/api/supply/overview?customer=lixiang_l9"
curl "http://localhost:8000/api/supply/defect-pareto?line=seat_rail&days=7"
```

---

## 6. 追溯管理 `/api/trace`

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/serial` | 序列号格式说明 |
| GET | `/serial/{serial}` | 单品全链路追溯，`line`（仅 seat_rail）、`direction` forward/backward、`window_hours`(1-24) |

- 序列号格式：`RAIL-YYYYMMDD-NNNNNN`（如 `RAIL-20260811-000042`）；不符 → 400，不存在 → 404。
- 追溯原理：产线仿真模型 1 slot = 1 件产品，全部工位同一 slot 共享同一时间戳。ST90 的 `serial_number` Tag → 下线时间 T90 → 在 [T90-window, T90+2m] 内逐工位查找 `_time == T90`（±1s）的记录，同时间戳字段即该件工艺参数/状态/报警码/检测结论。
- ⚠ 计数口径：上游工位 `sequence` = 全局尝试号（含 NG 分流件），ST90 `sequence` = 全局合格下线号，二者**永不相等**，因此追溯按时间戳匹配而非 sequence 等值（上游节点返回各自尝试号）。

```bash
curl "http://localhost:8000/api/trace/serial"
curl "http://localhost:8000/api/trace/serial/RAIL-20260811-000042?line=seat_rail&direction=forward&window_hours=4"
```

---

## 7. 服务端变更点（server.py）

1. 注册路由：`production_router` / `supply_router` / `trace_router`（前缀见上）。
2. 启动建表：`init_production_scm_tables()`（13 张新表，幂等，DB 未就绪静默失败下次重试）。
3. 调度器：`start_scm_scheduler()` / `stop_scm_scheduler()`（随 startup/shutdown 钩子启停，env 门控）。
4. 无热重载：改动后需重启服务进程生效。

---

## 8. 接口返回字段丰富（Phase 3，2026-08）

> 目标：前端页面可展示更多信息。全部为**纯新增字段**，既有字段与结构不变。

### 生产域 /api/production
- `GET /orders`：每单新增 `progress_pct`/`remaining_qty`/`duration_days`/`overdue`/`status_label`/`schedule_count`；根级新增 `summary`（`status_counts`/`plan_qty_total`/`actual_qty_total`/`overall_progress_pct`/`overdue_count`）。
- `GET /orders/gantt`：每行新增 `progress_pct`/`remaining_qty`；根级新增 `summary`（`n_orders`/`n_schedules`/`plan_qty_total`/`actual_qty_total`/`overall_progress_pct`/`plan_start_min`/`plan_end_max`）。
- `GET /orders/{order_no}`：新增 `progress_pct`/`status_label` + `schedule_summary`（`n_schedules`/`plan_qty_total`/`actual_qty_total`/`overall_progress_pct`/`n_stations_started`）。
- `GET /personnel`：每行新增 `skill_list`/`is_active`；根级新增 `summary`（`team_counts`/`n_active`）。
- `GET /personnel/{emp_no}`：新增 `skill_list`/`roster_count`/`recent_rosters`（近 7 条，含 `shift_label`/`weekday`）。
- `GET /rosters`：每行新增 `shift_label`/`weekday`；根级新增 `summary`（`n_records`/`shift_counts`/`line_counts`/`n_employees`/`shift_date_min`/`shift_date_max`）。
- `GET /maintenance`：每行新增 `due_in_days`/`is_overdue`/`overdue_days`/`duration_days`/`status_label`；根级新增 `summary`（`status_counts`/`overdue_count`/`upcoming_7d_count`）。
- `GET /ecn`：每行新增 `impact_count`/`status_label`；根级新增 `summary`（`status_counts`/`type_counts`）。
- `GET /ecn/{ecn_no}`：新增 `impact_count`/`status_label`/`days_open`/`is_effective`/`days_to_effective`。
- `GET /line-status`：新增 `n_stations`/`alarm_count`/`waiting_count`/`line_stats`/`daily`/`takt_time_s`/`target_daily_output`。

### 供应链域 /api/supply
- `GET /purchase-orders` 与详情：新增 `amount`/`remaining_qty`/`received_rate_pct`/`delivery_status`（received/cancelled/on_time/late/overdue/urgent/pending）/`delivery_status_label`/`status_label`/`days_to_expected`/`overdue_days`；列表根级新增 `summary`（`status_counts`/`total_amount`/`open_amount`/`overdue_count`/`arriving_7d_count`）。
- `GET /suppliers`：每行新增 `open_po_count`/`open_po_amount`/`n_scores`；根级新增 `summary`（`total`/`active_count`/`level_counts`/`n_scored`）。
- `GET /delivery-risks`：每行新增 `overdue`/`due_soon`/`risk_level_label`；根级新增 `overdue_count`/`due_soon_count`/`avg_risk_score`/`max_risk_score`/`top_risks`（原 `summary` 不变）。
- `GET /inventory`：每行新增 `stock_status`/`gap_qty`/`n_days_supply`；根级新增 `summary`（`n_items`/`total_on_hand`/`n_out_of_stock`/`n_low`/`n_ok`/`n_materials`）。
- `GET /intransit`：每行新增 `eta_days_left`/`overdue`/`is_arriving_soon`；根级新增 `summary`（`n_batches`/`total_intransit_qty`/`n_overdue`/`n_arriving_soon`/`supplier_count`）。
- `GET /forecast`：每品类新增 `history_total`/`last_history_value`/`avg_history_monthly`/`avg_forecast_monthly`/`growth_pct`/`forecast_month_labels`；`summary` 新增 `history_total`/`locked_floor_total`/`forecast_month_labels`。
- `GET /forecast/results`：每行新增 `history_total`/`last_history_value`/`forecast_max_monthly`/`forecast_min_monthly`；根级新增 `summary`（`n_categories`/`grand_total_forecast`/`n_categories_locked`）。
- `GET /orders`（销售）：根级新增 `summary`（`n_orders`/`total_qty`/`total_amount`/`locked_count`/`n_customers`/`n_categories`）。
- `GET /defect-pareto`：帕累托每行新增 `cumulative_count`/`cumulative_ratio`；根级新增 `station_ng_total`/`n_alarm_types`/`n_stations`/`top_defect`/`top_ng_station`。
- `GET /events`：根级新增 `summary`（`n_events`/`by_domain`/`by_type`/`latest_ts`）。
- `GET /overview`：新增 `inventory_total_on_hand`/`intransit_qty_total`/`open_po_count`/`open_po_amount`/`overdue_po_count`/`arriving_7d_count`/`po_total_amount`/`top_risks`/`recent_events`（原 `purchase_order_by_status`/`delivery_risk_summary` 不变）。

### 追溯域 /api/trace
- `GET /serial/{serial}`：新增 `production_date`/`day_sequence`/`n_missing`/`ok_rate_pct`/`found_stations`/`missing_stations`/`alarm_stations`/`ng_stations`/`first_station`/`last_station`/`trace_complete`。
- `GET /serial`（格式说明）：新增 `station_list`/`n_stations`/`query_example`。
