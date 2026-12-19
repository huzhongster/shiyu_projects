<!-- 生成物：由 gen_references.py 生成，勿手工编辑；修改 schema JSON 后重新生成 -->
# MySQL `production_scm` 域表结构

- **引擎**: mysql　**表数**: 13
- **说明**: 生产排程与供应链：工单/班次/设备保养/ECN/采购/供应商/交付风险等

## 表清单

| 表 | 说明 | 列数 | 索引 | 管理 |
|---|---|---|---|---|
| [`prod_order`](#prod_order) | 生产工单表（需求预测→MRP-lite→工单，与销售订单握手） | 15 | 4 | ✅ |
| [`prod_schedule`](#prod_schedule) | 工序排程表（工单×工位计划与实际进度） | 9 | 2 | ✅ |
| [`employee`](#employee) | 人员主数据表（工号/班组/技能证书） | 11 | 3 | ✅ |
| [`shift_roster`](#shift_roster) | 班组排班表（日期×班次×产线×人员） | 7 | 2 | ✅ |
| [`equip_maintain`](#equip_maintain) | 设备保养/维修计划与执行记录表 | 12 | 2 | ✅ |
| [`ecn_change`](#ecn_change) | 工程变更单表（ECN，生产与质量共享节点★） | 12 | 3 | ✅ |
| [`ecn_impact`](#ecn_impact) | 工程变更影响面表（三域通过 domain 共享引用★） | 7 | 2 | ✅ |
| [`purchase_order`](#purchase_order) | 采购单表（采购管理子节点） | 16 | 4 | ✅ |
| [`supplier`](#supplier) | 供应商主数据表（供应商管理子节点） | 11 | 2 | ✅ |
| [`supplier_score`](#supplier_score) | 供应商评分表（IQC 合格率驱动供应商评分★） | 10 | 2 | ✅ |
| [`forecast_result`](#forecast_result) | 需求预测结果表（每日跑批落库，需求预测子节点） | 11 | 2 | ✅ |
| [`delivery_risk`](#delivery_risk) | 交付风险巡检结果表（交付风险子节点） | 10 | 2 | ✅ |
| [`scm_event_log`](#scm_event_log) | 供应链事件日志表（MQTT 模拟流落地，供大屏/审计查询） | 7 | 2 | ✅ |

## prod_order

> 生产工单表（需求预测→MRP-lite→工单，与销售订单握手）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 工单ID |
| `order_no` | VARCHAR(64) | ✗ | 🟡UNI | - | - | 工单号（唯一） |
| `source_order_id` | VARCHAR(64) | ✓ |  | NULL | - | 来源销售订单号（aps_sales_orders.订单编号，MRP 握手点） |
| `product_category` | VARCHAR(128) | ✓ |  | NULL | - | 产品品类（如 主驾驶座椅-真皮-带电动按摩） |
| `product_code` | VARCHAR(64) | ✓ |  | NULL | - | 产品SKU |
| `qty` | INT | ✗ |  | 0 | - | 计划数量 |
| `actual_qty` | INT | ✗ |  | 0 | - | 实际完成数量 |
| `line_id` | VARCHAR(32) | ✓ |  | NULL | - | 产线ID（seat_rail / seat_line） |
| `priority` | VARCHAR(16) | ✗ |  | 'normal' | - | 优先级：urgent/normal/low |
| `plan_start` | DATETIME | ✓ |  | NULL | - | 计划开始时间 |
| `plan_end` | DATETIME | ✓ |  | NULL | - | 计划结束时间 |
| `status` | VARCHAR(24) | ✗ |  | 'planned' | - | 状态：planned/released/in_progress/completed/cancelled |
| `remark` | VARCHAR(255) | ✓ |  | NULL | - | 备注 |
| `created_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | - | 创建时间 |
| `updated_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | 更新时间 |

- 索引 `uk_order_no`: UNIQUE (order_no)
- 索引 `idx_status`: (status)
- 索引 `idx_line`: (line_id)
- 索引 `idx_plan`: (plan_start, plan_end)

## prod_schedule

> 工序排程表（工单×工位计划与实际进度）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 排程ID |
| `order_no` | VARCHAR(64) | ✗ |  | - | - | 工单号（关联 prod_order.order_no） |
| `station` | VARCHAR(32) | ✗ |  | - | - | 工序/工位（ST00-ST90 / FS01-FS11） |
| `seq` | INT | ✗ |  | 0 | - | 工序顺序 |
| `plan_qty` | INT | ✗ |  | 0 | - | 计划数量 |
| `actual_qty` | INT | ✗ |  | 0 | - | 实际完成数量 |
| `plan_start` | DATETIME | ✓ |  | NULL | - | 计划开始 |
| `plan_end` | DATETIME | ✓ |  | NULL | - | 计划结束 |
| `created_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | - | 创建时间 |

- 索引 `idx_order`: (order_no, seq)
- 索引 `idx_station`: (station)

## employee

> 人员主数据表（工号/班组/技能证书）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 人员ID |
| `emp_no` | VARCHAR(32) | ✗ | 🟡UNI | - | - | 工号（唯一） |
| `name` | VARCHAR(64) | ✗ |  | - | - | 姓名 |
| `team` | VARCHAR(32) | ✓ |  | NULL | - | 班组（如 A班/B班） |
| `skill_cert` | VARCHAR(128) | ✓ |  | NULL | - | 技能证书（焊工证/电工证/检验员等，逗号分隔） |
| `position` | VARCHAR(64) | ✓ |  | NULL | - | 岗位（操作员/班组长/质检员/设备员） |
| `phone` | VARCHAR(32) | ✓ |  | NULL | - | 联系电话 |
| `is_active` | TINYINT(1) | ✗ |  | 1 | - | 是否在职 |
| `remark` | VARCHAR(255) | ✓ |  | NULL | - | 备注 |
| `created_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | - | 创建时间 |
| `updated_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | 更新时间 |

- 索引 `uk_emp_no`: UNIQUE (emp_no)
- 索引 `idx_team`: (team)
- 索引 `idx_active`: (is_active)

## shift_roster

> 班组排班表（日期×班次×产线×人员）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 排班ID |
| `shift_date` | DATE | ✗ |  | - | - | 班次日期 |
| `shift` | VARCHAR(8) | ✗ |  | 'A' | - | 班次：A=白班 B=夜班 |
| `team` | VARCHAR(32) | ✓ |  | NULL | - | 班组 |
| `line_id` | VARCHAR(32) | ✓ |  | NULL | - | 产线ID |
| `emp_no` | VARCHAR(32) | ✗ |  | - | - | 工号（关联 employee.emp_no） |
| `created_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | - | 创建时间 |

- 索引 `idx_date_line`: (shift_date, line_id, shift)
- 索引 `idx_emp`: (emp_no)

## equip_maintain

> 设备保养/维修计划与执行记录表

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 保养记录ID |
| `equip_code` | VARCHAR(32) | ✗ |  | - | - | 设备编号（EQ-R10 / EQ01 等） |
| `maintain_type` | VARCHAR(16) | ✗ |  | '保养' | - | 类型：保养/维修/点检 |
| `plan_date` | DATE | ✗ |  | - | - | 计划日期 |
| `done_date` | DATE | ✓ |  | NULL | - | 完成日期 |
| `parts_cost` | DECIMAL(12,2) | ✓ |  | 0 | - | 备件费用（元） |
| `content` | VARCHAR(255) | ✓ |  | NULL | - | 保养/维修内容 |
| `status` | VARCHAR(16) | ✗ |  | 'planned' | - | 状态：planned/done/overdue/cancelled |
| `operator` | VARCHAR(64) | ✓ |  | NULL | - | 执行人 |
| `remark` | VARCHAR(255) | ✓ |  | NULL | - | 备注 |
| `created_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | - | 创建时间 |
| `updated_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | 更新时间 |

- 索引 `idx_equip`: (equip_code, plan_date)
- 索引 `idx_status`: (status)

## ecn_change

> 工程变更单表（ECN，生产与质量共享节点★）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 变更单ID |
| `ecn_no` | VARCHAR(64) | ✗ | 🟡UNI | - | - | 变更单号（唯一） |
| `ecn_type` | VARCHAR(16) | ✗ |  | - | - | 变更类型：工艺/设计/物料 |
| `affected_model` | VARCHAR(128) | ✓ |  | NULL | - | 受影响产品型号/SKU |
| `title` | VARCHAR(255) | ✓ |  | NULL | - | 变更标题 |
| `reason` | VARCHAR(255) | ✓ |  | NULL | - | 变更原因 |
| `status` | VARCHAR(24) | ✗ |  | 'draft' | - | 状态：draft/review/approved/rejected/implemented |
| `approved_by` | VARCHAR(64) | ✓ |  | NULL | - | 批准人 |
| `effective_date` | DATE | ✓ |  | NULL | - | 生效日期 |
| `created_by` | VARCHAR(64) | ✓ |  | NULL | - | 发起人 |
| `created_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | - | 创建时间 |
| `updated_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | 更新时间 |

- 索引 `uk_ecn_no`: UNIQUE (ecn_no)
- 索引 `idx_status`: (status)
- 索引 `idx_type`: (ecn_type)

## ecn_impact

> 工程变更影响面表（三域通过 domain 共享引用★）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 影响面ID |
| `ecn_no` | VARCHAR(64) | ✗ |  | - | - | 变更单号（关联 ecn_change.ecn_no） |
| `domain` | VARCHAR(16) | ✗ |  | - | - | 影响域：生产/质量/供应链 |
| `ref_table` | VARCHAR(64) | ✓ |  | NULL | - | 受影响表（如 device_parameter_specifications / aps_bom） |
| `ref_id` | VARCHAR(64) | ✓ |  | NULL | - | 受影响记录ID/编号 |
| `impact_desc` | VARCHAR(255) | ✓ |  | NULL | - | 影响描述 |
| `created_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | - | 创建时间 |

- 索引 `idx_ecn`: (ecn_no)
- 索引 `idx_domain`: (domain)

## purchase_order

> 采购单表（采购管理子节点）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 采购单ID |
| `po_number` | VARCHAR(64) | ✗ | 🟡UNI | - | - | 采购单号（唯一） |
| `material_code` | VARCHAR(64) | ✓ |  | NULL | - | 物料编码 |
| `material_name` | VARCHAR(128) | ✓ |  | NULL | - | 物料名称 |
| `supplier` | VARCHAR(64) | ✓ |  | NULL | - | 供应商名称 |
| `order_qty` | DECIMAL(14,2) | ✓ |  | 0 | - | 采购数量 |
| `received_qty` | DECIMAL(14,2) | ✓ |  | 0 | - | 已到货数量 |
| `unit_price` | DECIMAL(12,2) | ✓ |  | 0 | - | 单价（元） |
| `order_date` | DATE | ✓ |  | NULL | - | 下单日期 |
| `expected_arrival` | DATE | ✓ |  | NULL | - | 预计到货日期 |
| `actual_arrival` | DATE | ✓ |  | NULL | - | 实际到货日期 |
| `related_order_no` | VARCHAR(64) | ✓ |  | NULL | - | 关联销售订单号（需求驱动） |
| `status` | VARCHAR(16) | ✗ |  | 'draft' | - | 状态：draft/issued/in_transit/received/cancelled |
| `remark` | VARCHAR(255) | ✓ |  | NULL | - | 备注 |
| `created_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | - | 创建时间 |
| `updated_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | 更新时间 |

- 索引 `uk_po_no`: UNIQUE (po_number)
- 索引 `idx_status`: (status)
- 索引 `idx_arrival`: (expected_arrival)
- 索引 `idx_supplier`: (supplier)

## supplier

> 供应商主数据表（供应商管理子节点）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 供应商ID |
| `supplier_code` | VARCHAR(32) | ✗ | 🟡UNI | - | - | 供应商编码（唯一） |
| `name` | VARCHAR(128) | ✗ |  | - | - | 供应商名称 |
| `category` | VARCHAR(64) | ✓ |  | NULL | - | 供货品类（钢卷/紧固件/线束/外协加工等） |
| `contact` | VARCHAR(64) | ✓ |  | NULL | - | 联系人 |
| `phone` | VARCHAR(32) | ✓ |  | NULL | - | 联系电话 |
| `address` | VARCHAR(255) | ✓ |  | NULL | - | 地址 |
| `is_active` | TINYINT(1) | ✗ |  | 1 | - | 是否合作中 |
| `remark` | VARCHAR(255) | ✓ |  | NULL | - | 备注 |
| `created_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | - | 创建时间 |
| `updated_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | 更新时间 |

- 索引 `uk_supplier_code`: UNIQUE (supplier_code)
- 索引 `idx_active`: (is_active)

## supplier_score

> 供应商评分表（IQC 合格率驱动供应商评分★）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 评分ID |
| `supplier_code` | VARCHAR(32) | ✗ |  | - | - | 供应商编码（关联 supplier.supplier_code） |
| `score_period` | VARCHAR(16) | ✗ |  | 'monthly' | - | 评分周期：monthly/quarterly |
| `period_label` | VARCHAR(16) | ✓ |  | NULL | - | 周期标签（如 2026-08） |
| `quality_score` | DECIMAL(5,2) | ✓ |  | NULL | - | 质量得分（IQC 合格率×100） |
| `delivery_score` | DECIMAL(5,2) | ✓ |  | NULL | - | 交付得分（准时交付率×100） |
| `total_score` | DECIMAL(5,2) | ✓ |  | NULL | - | 综合得分（加权） |
| `level` | VARCHAR(8) | ✓ |  | NULL | - | 等级：A/B/C/D |
| `evaluated_at` | DATETIME | ✗ |  | - | - | 评估时间 |
| `remark` | VARCHAR(255) | ✓ |  | NULL | - | 备注 |

- 索引 `idx_supplier_period`: (supplier_code, period_label)
- 索引 `idx_level`: (level)

## forecast_result

> 需求预测结果表（每日跑批落库，需求预测子节点）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 预测结果ID |
| `customer` | VARCHAR(64) | ✓ |  | NULL | - | 客户标识（如 lixiang_l9） |
| `category` | VARCHAR(128) | ✗ |  | - | - | 产品品类 |
| `horizon` | INT | ✗ |  | 6 | - | 展望月数 |
| `history_months` | JSON | ✓ |  | NULL | - | 历史月份序列 |
| `history_values` | JSON | ✓ |  | NULL | - | 历史需求序列 |
| `forecast_values` | JSON | ✓ |  | NULL | - | 预测需求序列 |
| `forecast_total` | DECIMAL(14,2) | ✓ |  | 0 | - | 展望期预测总量 |
| `locked_floor` | DECIMAL(14,2) | ✓ |  | 0 | - | 锁单需求下限 |
| `method` | VARCHAR(32) | ✓ |  | NULL | - | 预测方法（holt_winters/moving_average） |
| `calculated_at` | DATETIME | ✗ |  | - | - | 计算时间 |

- 索引 `idx_customer_cat`: (customer, category, calculated_at)
- 索引 `idx_calc_time`: (calculated_at)

## delivery_risk

> 交付风险巡检结果表（交付风险子节点）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 风险ID |
| `order_id` | VARCHAR(64) | ✗ |  | - | - | 销售订单号（aps_sales_orders.订单编号） |
| `customer_id` | VARCHAR(64) | ✓ |  | NULL | - | 客户名称 |
| `product_code` | VARCHAR(64) | ✓ |  | NULL | - | 产品SKU |
| `due_date` | DATE | ✓ |  | NULL | - | 交付日期 |
| `days_left` | INT | ✓ |  | NULL | - | 剩余交付天数 |
| `risk_level` | VARCHAR(8) | ✗ |  | 'low' | - | 风险等级：high/medium/low |
| `risk_score` | INT | ✗ |  | 0 | - | 风险评分（0-100） |
| `reason` | VARCHAR(255) | ✓ |  | NULL | - | 风险原因 |
| `checked_at` | DATETIME | ✗ |  | - | - | 巡检时间 |

- 索引 `idx_order_time`: (order_id, checked_at)
- 索引 `idx_level`: (risk_level)

## scm_event_log

> 供应链事件日志表（MQTT 模拟流落地，供大屏/审计查询）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 事件ID |
| `domain` | VARCHAR(32) | ✗ |  | - | - | 事件域：inventory/logistics/purchase/supplier/ecn |
| `event_type` | VARCHAR(32) | ✗ |  | - | - | 事件类型：stock_level/arrival/order_status/score/issued |
| `event_key` | VARCHAR(64) | ✓ |  | NULL | - | 业务主键（po_number/supplier_code/ecn_no 等） |
| `payload` | JSON | ✓ |  | NULL | - | 事件负载（JSON） |
| `ts` | DATETIME | ✗ |  | - | - | 事件时间 |
| `created_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | - | 落库时间 |

- 索引 `idx_domain_ts`: (domain, ts)
- 索引 `idx_key`: (event_key)
