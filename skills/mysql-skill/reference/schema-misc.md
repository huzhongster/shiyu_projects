<!-- 生成物：由 gen_references.py 生成，勿手工编辑；修改 schema JSON 后重新生成 -->
# MySQL `misc` 域表结构

- **引擎**: mysql　**表数**: 12
- **说明**: 杂项：座椅设备台账（seat_device_master）、每日报警统计

## 表清单

| 表 | 说明 | 列数 | 索引 | 管理 |
|---|---|---|---|---|
| [`seat_device_master`](#seat_device_master) | 座椅产线设备主数据表-所有工位/设备/辅助区/产品/物料/异常节点 | 13 | 4 | ✅ |
| [`daily_alarm_stats`](#daily_alarm_stats) | 每日PLC产线报警统计表 | 9 | 3 | ✅ |
| [`aps_sales_orders`](#aps_sales_orders) | Excel 导入（sheet: 客户订单半年），中文列名，结构随导入文件重建 | 0 | 0 | ❌仅文档 |
| [`aps_order_changes`](#aps_order_changes) | Excel 导入（sheet: 订单变更记录），中文列名，结构随导入文件重建 | 0 | 0 | ❌仅文档 |
| [`aps_bom`](#aps_bom) | Excel 导入（sheet: BOM），中文列名，结构随导入文件重建 | 0 | 0 | ❌仅文档 |
| [`aps_inventory`](#aps_inventory) | Excel 导入（sheet: 库存），中文列名，结构随导入文件重建 | 0 | 0 | ❌仅文档 |
| [`aps_material_intransit`](#aps_material_intransit) | Excel 导入（sheet: 在途物料表），中文列名，结构随导入文件重建 | 0 | 0 | ❌仅文档 |
| [`aps_labor_hours`](#aps_labor_hours) | Excel 导入（sheet: 人力工时表），中文列名，结构随导入文件重建 | 0 | 0 | ❌仅文档 |
| [`aps_line_resources`](#aps_line_resources) | Excel 导入（sheet: 产线资源表1），中文列名，结构随导入文件重建 | 0 | 0 | ❌仅文档 |
| [`aps_motor_noise_test`](#aps_motor_noise_test) | Excel 导入（sheet: 电机噪音检测表），中文列名，结构随导入文件重建 | 0 | 0 | ❌仅文档 |
| [`aps_outsourcing`](#aps_outsourcing) | Excel 导入（sheet: 外协产能表），中文列名，结构随导入文件重建 | 0 | 0 | ❌仅文档 |
| [`aps_anomaly_history`](#aps_anomaly_history) | Excel 导入（sheet: 异常情况），中文列名，结构随导入文件重建 | 0 | 0 | ❌仅文档 |

## seat_device_master

> 座椅产线设备主数据表-所有工位/设备/辅助区/产品/物料/异常节点

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 自增主键 |
| `device_id` | VARCHAR(20) | ✗ | 🟡UNI | - | - | 设备/工位ID（如FS02、EQ01、A01、P03） |
| `device_name` | VARCHAR(200) | ✗ |  | - | - | 设备/工位名称 |
| `category` | ENUM('station','equipment','auxiliary','product','material','error') | ✗ |  | - | - | 节点类型 |
| `sub_type` | VARCHAR(50) | ✓ |  | NULL | - | 子类型（如welding/inspection/robot/press等） |
| `parent_device_id` | VARCHAR(20) | ✓ |  | NULL | - | 关联父设备ID（工位关联设备时填写） |
| `influx_measurement` | VARCHAR(50) | ✓ |  | NULL | - | InfluxDB measurement名称 |
| `mqtt_topic` | VARCHAR(200) | ✓ |  | NULL | - | MQTT topic |
| `is_active` | TINYINT(1) | ✗ |  | 1 | - | 是否启用（1=启用, 0=停用） |
| `sort_order` | INT | ✗ |  | 0 | - | 排序序号（工艺流顺序） |
| `tags_json` | JSON | ✓ |  | NULL | - | 额外标签信息（JSON格式） |
| `created_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | - | 创建时间 |
| `updated_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | 更新时间 |

- 索引 `uk_device_id`: UNIQUE (device_id)
- 索引 `idx_category`: (category)
- 索引 `idx_parent_device`: (parent_device_id)
- 索引 `idx_active_order`: (is_active, sort_order)

## daily_alarm_stats

> 每日PLC产线报警统计表

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✗ | 🔴PRI | - |  auto_increment | 自增主键 |
| `report_date` | DATE | ✗ | 🟡UNI | - | - | 统计日期 |
| `total_events` | INT | ✗ |  | 0 | - | 异常事件总数 |
| `error_events` | INT | ✗ |  | 0 | - | ERROR 级别事件数 |
| `alarm_signals` | INT | ✗ |  | 0 | - | 独立报警信号数 |
| `error_pct` | DECIMAL(5,2) | ✗ |  | 0.00 | - | ERROR 占比 (%) |
| `alarm_pct` | DECIMAL(5,2) | ✗ |  | 0.00 | - | 独立报警占比 (%) |
| `created_at` | DATETIME | ✗ |  | CURRENT_TIMESTAMP | - | 记录创建时间 |
| `updated_at` | DATETIME | ✗ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | 记录更新时间 |

- 索引 `PRIMARY`: UNIQUE (id)
- 索引 `uk_date`: UNIQUE (report_date)
- 索引 `idx_report_date`: (report_date)

## aps_sales_orders

> Excel 导入（sheet: 客户订单半年），中文列名，结构随导入文件重建
> ⚠️ 由 import_excel_to_mysql.py 全量 drop+create，勿手工维护

（结构动态生成，无固定列。详见 note）

## aps_order_changes

> Excel 导入（sheet: 订单变更记录），中文列名，结构随导入文件重建
> ⚠️ 由 import_excel_to_mysql.py 全量 drop+create，勿手工维护

（结构动态生成，无固定列。详见 note）

## aps_bom

> Excel 导入（sheet: BOM），中文列名，结构随导入文件重建
> ⚠️ 由 import_excel_to_mysql.py 全量 drop+create，勿手工维护

（结构动态生成，无固定列。详见 note）

## aps_inventory

> Excel 导入（sheet: 库存），中文列名，结构随导入文件重建
> ⚠️ 由 import_excel_to_mysql.py 全量 drop+create，勿手工维护

（结构动态生成，无固定列。详见 note）

## aps_material_intransit

> Excel 导入（sheet: 在途物料表），中文列名，结构随导入文件重建
> ⚠️ 由 import_excel_to_mysql.py 全量 drop+create，勿手工维护

（结构动态生成，无固定列。详见 note）

## aps_labor_hours

> Excel 导入（sheet: 人力工时表），中文列名，结构随导入文件重建
> ⚠️ 由 import_excel_to_mysql.py 全量 drop+create，勿手工维护

（结构动态生成，无固定列。详见 note）

## aps_line_resources

> Excel 导入（sheet: 产线资源表1），中文列名，结构随导入文件重建
> ⚠️ 由 import_excel_to_mysql.py 全量 drop+create，勿手工维护

（结构动态生成，无固定列。详见 note）

## aps_motor_noise_test

> Excel 导入（sheet: 电机噪音检测表），中文列名，结构随导入文件重建
> ⚠️ 由 import_excel_to_mysql.py 全量 drop+create，勿手工维护

（结构动态生成，无固定列。详见 note）

## aps_outsourcing

> Excel 导入（sheet: 外协产能表），中文列名，结构随导入文件重建
> ⚠️ 由 import_excel_to_mysql.py 全量 drop+create，勿手工维护

（结构动态生成，无固定列。详见 note）

## aps_anomaly_history

> Excel 导入（sheet: 异常情况），中文列名，结构随导入文件重建
> ⚠️ 由 import_excel_to_mysql.py 全量 drop+create，勿手工维护

（结构动态生成，无固定列。详见 note）
