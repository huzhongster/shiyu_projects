---
name: jac-mysql-skill
description: 江淮尊界 S800 MES 库（MySQL jac_poc_mes，19 张表）的结构探查与口径正确的只读取数技能。当问题涉及拧紧结果、车辆、缺陷事件、SPC 事件、过程路线规格限、设备健康、供应商/IQC/整改等结构化数据，或需要确认"哪张表有哪些列、时间列叫什么、行数是多少"时使用；内含双投影不可相加、快照表去重、ts/status_code/error_code 真实列名等易错口径，以及只读 SQL 保护。
license: internal-poc
compatibility: 需要 MySQL 8.0 上的 jac_poc_mes 库与 skills/_shared/jac_db.py；Python 3.12
allowed-tools: mes_sql list_points describe_point point_capability run_skill
metadata:
  domain: jac-zunjie-s800
  store: mysql
  version: "1.0"
  owner: jac-poc
---

# jac-mysql-skill

MES 结构化数据（MySQL `jac_poc_mes`）的**唯一取数入口**。所有 SQL 一律只读：
底层 `jac_db._assert_readonly` 会拒绝非 `SELECT/WITH/SHOW` 开头的语句，并在
剔除字符串字面量后扫描写操作关键字（所以 `delete_flag` 这类列名不会误伤）。

## 一、必须遵守的五条口径

1. **`mes_tightening_result` 与 InfluxDB 的 `tightening_result` 是同一事实的
   两个投影**（各 230,048 条）。问"一共多少条拧紧记录"只能报 **230,048**，
   相加得 460,096 是错的。
2. **快照表必须去重**：`mes_equipment_health`、`mes_supplier_profile` 没有唯一
   键，按 `snapshot_date` 有多期快照。默认取 `MAX(snapshot_date)`，或按
   `equipment_id` / `supplier_code` 分组取最新一期，否则同一个设备会被算多次。
3. **列名容易记错**，以本文件为准（见第二节时间列表）。
4. **判 NOK 用 `status_code = 'NOK'`**，不要用 `error_code IS NOT NULL` 反推
   （历史数据里两者并不总是同现）。
5. **`mes_curve_feature` 只保留约 20% 的 OK 曲线**（NOK 曲线 100% 保留），
   因此它**不能**用来算 NOK 率或良率，只能做曲线形态/散布分析。

## 二、表与时间列对照（最常踩的坑）

| 表 | 时间列 | 说明 |
|---|---|---|
| `mes_tightening_result` | `ts` | **不是** `tighten_time`；230,048 行 |
| `mes_defect_event` | `detect_time` | 缺陷事件，`defect_code` 只有 6 种 |
| `mes_spc_event` | `trigger_time` | `rule_name` / `chart_type` / `alarm_level` |
| `mes_iqc_inspection` | `inspect_date` | **不是** `inspect_time`（查询会报 Unknown column） |
| `mes_rectify_order` | `create_time` | 整改单 |
| `mes_vehicle` | `produce_date` | 4,108 台 |
| `mes_equipment_health` | `snapshot_date` | 快照表，需去重 |
| `mes_supplier_profile` | `snapshot_date` | 快照表，需去重 |
| `mes_work_order` | `plan_date` | 工单 |
| `mes_curve_feature` | 无（按 `record_id` 关联） | 仅约 20% OK 曲线 |

## 三、常用字段

- 拧紧结果：`record_id, vin, order_no, station_code, point_id, part_name,
  tool_id, ts, target_torque, peak_torque, final_torque, final_angle,
  status_code, error_code, tighten_seq, operator_id, shift, curve_id, bolt_lot`
- 点位编码：`LH/RH/LR/RR` + `-` + `01`…`14`（4 门 × 14 = 56 个点）。门别用
  `SUBSTRING(point_id, 1, 2)` 取。
- 班次：`shift` 取值 `A` / `B`。A 班 06:00–14:00，B 班 14:00–22:30，周日停产。
  跨班次的 `min/max` 会被停机时段的空采样污染。
- 规格限：**以 `mes_process_route` / `conf/jac_spec_limits.json` 为准**
  （`target_torque / lower_torque / upper_torque`），不要用 ±3σ 反推。

## 四、子命令

```bash
# 19 张表的精确行数（不是 InnoDB 估算值）
python scripts/main.py inventory --json

# 某张表的列名/类型/注释（先查列名，再写 SQL）
python scripts/main.py columns mes_iqc_inspection --json

# 受保护的只读取数；不给 LIMIT 时自动补 --limit
python scripts/main.py query "SELECT point_id, COUNT(*) c FROM mes_tightening_result GROUP BY point_id" --limit 10 --json

# NOK 归因：door / error / shift / tool / point / operator / day
python scripts/main.py nok --group door --days 30 --json

# 缺陷事件分布（6 种缺陷码）
python scripts/main.py defects --days 30 --json

# 口径自检：时间列是否存在、快照表重复度、缺陷码集合、曲线表 OK 保留比例
python scripts/main.py check --json
```

## 五、拿到结果后的写法

- 报数必须带**窗口 + 表名 + 分母**三要素，例如
  "近 30 天（26 个生产日）`mes_tightening_result` 75,712 条，NOK 491 条，NOK 率 0.649%"。
- 相关性/显著性不足时只说"描述性差异"，不要给因果结论。
- 查不到就明说查不到，并列出**缺哪个字段/哪张表**，不要用别的口径凑一个数。
