---
name: jac-mysql-skill
description: 江淮涂装车间 MES 库（MySQL jac_paint_mes，24 张表）的结构探查与口径正确的只读取数技能。覆盖 56 个涂装工艺参数点的实测结果（膜厚、色差ΔE、PMT、施工黏度、固体分等）、4,108 台车身、190 条缺陷、30 条 SPC 事件、14 家涂料/化工供应商与 IQC 来料检验、100 台涂装设备的六测点台账、5 条故事线（S1 批次黏度、S2 叶轮积漆、S3 轴承磨损、S4 闪干清线、S5 轴承温度）。当问题涉及"哪张表有哪些列""时间列叫什么""一共多少条参数记录""按工序/测点/批次怎么归因"时使用；内含 measure_value/status_code/error_code/batch_no/equipment_id/ts 真实列名、快照表去重、禁止旧域表等硬口径。数据基线包括 56 个涂装工艺参数点（膜厚/色差ΔE/PMT/施工黏度）、100 台涂装设备六测点 UNB/VIB/BRG/TMP/CUR/SPD、14 家涂料/化工供应商与 5 条故事线。
license: internal-poc
compatibility: 只读 MySQL 8.0 的 jac_paint_mes 库（24 张涂装表）+ skills/_shared/jac_db.py；TDengine paint_ts 与 Neo4j Paint* 由其它技能负责，本技能不查；Python 3.12
allowed-tools: mes_sql list_points describe_point point_capability run_skill
metadata:
  domain: jac-zunjie-s800
  store: mysql
  version: "2.0"
  owner: jac-poc
---

# jac-mysql-skill

涂装 MES 结构化数据（MySQL `jac_paint_mes`）的**唯一取数入口**。所有 SQL 一律只读：
底层 `jac_db._assert_readonly` 会拒绝非 `SELECT/WITH/SHOW` 开头的语句，并在
剔除字符串字面量后扫描写操作关键字。

## 一、必须遵守的六条口径

1. **`mes_paint_param_result` 是涂装工艺参数结果的唯一存放处**（230,048 条 =
   4,108 台车身 × 56 个参数点）。问"一共多少条涂装参数记录"只能报 **230,048**；
   TDengine 的 `paint_ts.st_equip_metric` 是 100 台设备的分钟级宽表
   （× 8 个测点列；行数与覆盖范围以实时查询为准），不同物理量、不同粒度，**禁止相加**。
2. **列名固定为** `measure_value`（实测值）/ `status_code`（OK/NOK）/
   `error_code`（E-LOW/E-HIGH/E-DEV）/ `batch_no`（涂料批次）/
   `equipment_id`（区域/系统/设备三元组）/ `ts`（时间）。没有 torque/angle
   这类旧列，也不存在 `tighten_time`。
3. **快照表必须去重**：`mes_equipment_health`（7,900 行 = 100 台 × 79 天）、
   `mes_supplier_profile`（42 行 = 14 家 × 3 期）没有唯一键，按
   `snapshot_date` 取最新一期，否则同一设备/供应商会被算多次。
4. **判 NOK 用 `status_code = 'NOK'`**，不要用 `error_code IS NOT NULL` 反推。
5. **`mes_paint_curve_feature` 只保留约 20% 的 OK 曲线**（NOK 曲线 100% 保留），
   因此它**不能**用来算 NOK 率或良率，只能做曲线形态/散布分析。
6. **不要查旧域表**：`mes_tightening_result` / `mes_curve_feature` /
   `mes_process_route` / `mes_tool_metric` / `mes_bolt_lot` 不属于涂装库；
   `check` 子命令会把它们当成阻断项。

## 二、24 张表与时间列对照

| 表 | 时间列 | 说明 |
|---|---|---|
| `mes_paint_param_result` | `ts` | 230,048 行，56 点 × 4,108 车 |
| `mes_paint_process_spec` | 无 | 56 行工艺规格（target/lsl/usl/nature） |
| `mes_paint_curve_feature` | 无（按 `record_id`） | 约 20% OK 曲线 + 全部 NOK 曲线 |
| `mes_defect_event` | `detect_time` | 190 条，10 种缺陷码 |
| `mes_spc_event` | `trigger_time` | 30 条判异事件 |
| `mes_iqc_inspection` | `inspect_date` | 3,081 条来料检验，**不是** inspect_time |
| `mes_rectify_order` | `create_time` | 17 张整改单 |
| `mes_vehicle` | `produce_date` | 4,108 台车身 |
| `mes_equipment_health` | `snapshot_date` | 7,900 行快照，需去重 |
| `mes_supplier_profile` | `snapshot_date` | 42 行快照，需去重 |
| `mes_work_order` | `plan_date` | 158 张工单 |
| `mes_supplier_delivery` | `actual_date` | 182 条交付记录 |
| `mes_supplier_audit` | `audit_date` | 24 条供应商审核 |
| `mes_supplier_process_sample` | `measured_at` | 2,370 条供应商过程样本 |

其余主数据/关系表（`mes_equipment`、`mes_supplier`、`mes_material_bom`、
`mes_supplier_material`、`mes_supplier_metric_spec`、`mes_fmea_failure_mode`、
`mes_trace_link` 与 3 张 POC 表）见 `inventory` 输出。

## 三、常用字段与取值

- 参数结果：`record_id, vin, order_no, process_code, process_name, station_code,
  point_id, param_name, equipment_id, ts, measure_value, target_value,
  lower_limit, upper_limit, unit, status_code, error_code, sample_seq,
  operator_id, shift, curve_id, batch_no`
- 参数点号：工序前缀 `PT/ED/OV/ZT/MQ/TS/RW/QC/SJ/SS` + `-` + 两位序号，
  例如 `MQ-03`（色差ΔE）、`ZT-08`（中涂 PMT）、`QC-04`（附着力等级）。
  门别式编码在涂装域不存在，按 `process_code` 或点号前缀分组即可。
- 涂料批次：`LOT-ED-2608-A`、`LOT-ZT-2609-A`、`LOT-MQ-2610-A/B/C`，共 5 个。
- 班次：`shift` 取值 `A` / `B`；A 班 06:00–14:00，B 班 14:30–22:30；历史演示数据按 MES 排产表口径，当前生产日历默认按工作日规则（周末非生产）。
- 规格限：**以 `mes_paint_process_spec` / `conf/jac_spec_limits.json` 为准**
  （`target_value / lower_limit / upper_limit`），不要用 ±3σ 反推。

## 四、子命令

```bash
# 24 张表的精确行数（不是 InnoDB 估算值）
python scripts/main.py inventory --json

# 某张表的列名/类型/注释（先查列名，再写 SQL）
python scripts/main.py columns mes_iqc_inspection --json

# 受保护的只读取数；不给 LIMIT 时自动补 --limit
python scripts/main.py query "SELECT point_id, COUNT(*) c FROM mes_paint_param_result GROUP BY point_id" --limit 10 --json

# NOK 归因：process / point / error / shift / equipment / operator / batch / day
python scripts/main.py nok --group process --days 30 --json

# 涂装缺陷事件分布（10 种缺陷码）
python scripts/main.py defects --days 30 --json

# 口径自检：时间列、快照重复、缺陷码、曲线保留比例、旧表
python scripts/main.py check --json
```

## 五、拿到结果后的写法

- 报数必须带**窗口 + 表名 + 分母**，例如
  "近 30 天 `mes_paint_param_result` 75,712 条，NOK 491 条，NOK 率 0.649%"。
- 相关性/显著性不足时只说"描述性差异"，不要给因果结论。
- 查不到就明说查不到，并列出**缺哪个字段/哪张表**，不要用别的口径凑一个数。

## 六、环境与连接（测试 / 生产）

`jac_db.db_config()` 与 `jac_archive.archive_config()` 都走
`skills/_shared/jac_datasource.py`，按 `mysql` / `archive_mysql` / `legacy_mysql`
三段分别解析（测试端是 MySQL 3306，生产端是 GaussDB `10.120.35.2:8000`、
schema `jac_paint_mes`）：

| 优先级 | 来源 |
| --- | --- |
| 1 | `JAC_DB_*` / `JAC_ARCHIVE_DB_*` / `JAC_GAUSS_DB_NAME` / `JAC_MES_DB_SCHEMA` |
| 2 | `config/env/{JAC_ENV}/db_config.json` 对应段 |
| 3 | `config/db_config.json` 对应段 |
| 4 | 内置默认（127.0.0.1:3306） |

- SQL 一律用 `%s` 占位（由方言层决定是否转 `$1`），**不要拼接库名/schema**，也不要写死后缀 `paint_ts` 之类的库名。
- `dialect=gaussdb` 时端口默认 5432、默认库名 `jac_paint_agent`；生产覆盖层已显式给出 8000，无需手改。
- `JAC_ENV=prod` 解析到回环地址直接 `ConfigError`（避免生产读测试库后"查不到数据"但不报错）。
- 排查：`python skills/_shared/selftest.py --datasources`。

## 近期补充：仅 MES 24 表，归档运维表不在 mes_sql 范围

- 本技能只读 `jac_paint_mes` 的 24 张 MES 表；`jac_warning_ticket`、分域 warning 表、`jac_area_silence`、`jac_notify_outbox`、`jac_equipment_nonprod_window`、`jac_production_calendar_override`、`jac_health_score_snapshot`、`jac_tightening_rootcause_analysis` 等运行期运维表位于归档库 `jac_paint_agent`，请使用 `jac-warning-ops` 查询，不要用 `mes_sql` 尝试访问或据此判断“无数据”。
