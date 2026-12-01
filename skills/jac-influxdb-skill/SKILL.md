---
name: jac-influxdb-skill
description: 江淮尊界 S800 工厂时序库（InfluxDB 2.1 bucket poc_ts）的探查与口径正确的聚合技能。当问题涉及设备/工具的过程参数（轴端温度 P-TMP、电流 P-CUR、转速 P-SPD、焊接电流 P-CURW、电极压力 P-FORC、焊接周波 P-CYC、涂料流量 P-FLOW、烘箱湿度 P-HUM、静电电压 P-HV 等 9 个 param_code）、环境温湿度（mes_env_metric 的 P-TMT/P-HMT）、拧紧结果的时序投影，或需要算趋势/漂移/波动/退化速率时使用；内含 P-TMP 双重语义必须先按设备过滤、Flux 只能用 RFC3339 时间窗、空转样本会污染极值、tightening_result 无 record_id 等硬口径。
license: internal-poc
compatibility: 需要 InfluxDB 2.1.x（org shiyu / bucket poc_ts）与 skills/_shared/jac_ts.py；Python 3.12
allowed-tools: ts_query ts_profile run_skill mes_sql
metadata:
  domain: jac-zunjie-s800
  store: influxdb
  version: "1.0"
  owner: jac-poc
---

# jac-influxdb-skill

时序库 `poc_ts` 的取数入口。三个 measurement：

| measurement | 用途 | 关键 tag | 数值 field |
|---|---|---|---|
| `mes_tool_metric` | 工具/设备运行参数（**9 个** `param_code`） | `param_code`, `equipment`, `line`, `station` | `value`, `status`, `alarm_code` |
| `mes_env_metric` | 环境温湿度（`P-TMT`/`P-HMT`） | `param_code`, `equipment`, `line` | `value` |
| `tightening_result` | 拧紧结果的时序投影（230,048 点） | `line`, `point_id`, `shift`, `station`, `tool_id` | `final_torque`, `final_angle`, `peak_torque`, `ok`, `vin` |

## 一、六条硬口径（违反就会得到看似合理的错答案）

1. **`P-TMP` 有双重语义**，必须按 `equipment` 过滤：
   `PT-*`（喷涂设备，均值 ≈141 ℃）与 `TQ-*`（拧紧工具，均值 ≈38 ℃）混在一起时，
   组均值比 3.72，任何"平均温度"都没有物理意义。技能在缺 `equipment` 时
   直接返回 `need_filter` 并列出各设备均值，不会硬算。
2. **时间窗只能用 RFC3339 字符串**。给 `range(start:)` 传整数纳秒时
   InfluxDB 2.1.1 **静默返回 0 行**，不报错——这是本项目最贵的坑。
3. **算极值/波动前必须剔除空转样本**：22:30 之后与 06:00 之前、以及周日，
   采集仍在继续但产线停着，会把 `min/max` 拉偏。`idle-check` 显示空转样本占
   45%，把极差放大 ~1.7%。
4. **`tightening_result` 没有 `record_id`**，不能与 MySQL 逐行对齐；
   只能按 `(ts, point_id, tool_id)` 三元组关联。
5. **不要与 MySQL 相加**。`tightening_result` 与 MySQL `mes_tightening_result`
   是同一事实的两个投影（各 230,048 条），相加得 460,096 是错的。
6. **``param_code`` 是 bucket 级 tag，不是 measurement 级**：`P-TMT` 只住在
   `mes_env_metric`（环境温度），拿它去 `mes_tool_metric` 查会得到 0 行。
   取数前先跑 `matrix`。

### param_code → 数据所在位置（实测 2026-08-01 ~ 11-13，`matrix` 可复核）

全库共 **11 个** `param_code`：`mes_tool_metric` 9 个，`mes_env_metric` 2 个。

| param_code | 含义 / 单位 | measurement | 挂在哪些设备 | 点数 |
|---|---|---|---|---|
| `P-SPD` | 主轴转速 rpm | `mes_tool_metric` | `TQ-011`~`TQ-026`（16 台） | 251,536 |
| `P-CUR` | 电机电流 A | `mes_tool_metric` | `TQ-011`~`TQ-026` | 251,536 |
| `P-TMP` | 轴端温度 ℃ **（双重语义之一）** | `mes_tool_metric` | `TQ-*` 16 台 | （见下行合计） |
| `P-TMP` | 烘箱温度 ℃ **（双重语义之二）** | `mes_tool_metric` | `PT-011`~`PT-014`（4 台） | `P-TMP` 合计 314,420 |
| `P-CURW` | 焊接电流 kA | `mes_tool_metric` | `WD-011`~`WD-014` | 62,884 |
| `P-FORC` | 电极压力 kN | `mes_tool_metric` | `WD-011`~`WD-014` | 62,884 |
| `P-CYC` | 焊接周波 cyc | `mes_tool_metric` | `WD-011`~`WD-014` | 62,884 |
| `P-FLOW` | 涂料流量 mL/min | `mes_tool_metric` | `PT-011`~`PT-014` | 62,884 |
| `P-HUM` | 烘箱湿度 %RH | `mes_tool_metric` | `PT-011`~`PT-014` | 62,884 |
| `P-HV` | 静电电压 kV | `mes_tool_metric` | `PT-011`~`PT-014` | 62,884 |
| `P-TMT` | 环境温度 ℃ | **`mes_env_metric`** | `ENV-01`, `ENV-02` | 36,616 |
| `P-HMT` | 环境湿度 %RH | **`mes_env_metric`** | `ENV-01`, `ENV-02` | 36,616 |

> **`P-TMT` 只在 `mes_env_metric` 里存在（环境温度，≈22 ℃）**。`mes_tool_metric`
> 里**没有** `P-TMT`——拧紧扭矩的事实源是 MySQL `mes_tightening_result.final_torque`
> 与 `tightening_result` measurement 的 `final_torque` field，不是某个 `param_code`。
> 拿 `P-TMT` 去 `mes_tool_metric` 查只会得到 0 行。

> **`P-TMP` 才是同名不同义的那一个**：`equipment=~"TQ-.*"` 是轴端温度（≈37.5 ℃），
> `equipment=~"PT-.*"` 是烘箱温度（≈141 ℃），组均值相差 3.8 倍。
> 必须带 `equipment` 或在 `matrix` 里先确认语义。

## 二、Flux 语法注意

- 所有函数参数用**冒号**：`limit(n: 2)`、`aggregateWindow(every: 1d, fn: mean, createEmpty: false)`
- 维度过滤要用 `r.param_code`（snake_case tag），数值是 `r.value`，**不是** `paramValue`
- `schema.*` 查询结果**没有 `_time` 列**，直接 `record.get_time()` 会抛 `KeyError`
- **`mes_env_metric` 有一个 `status`（string）字段**，不写 `_field == "value"`
  就 `keep(columns: ["_value"])` 会报
  `schema collision detected: column "_value" is both of type float and int`。
  任何聚合前先锁 `_field`。
- 一次 Point 有 5 个 field，会把结果摊成 5 行；数点数必须
  `filter(fn: (r) => r._field == "ok")` 再 `count()`

## 三、子命令

```bash
# 三个 measurement、11 个 param_code
python scripts/main.py measurements --json
python scripts/main.py params --json

# ⭐ 取数前必跑：param → measurement/设备 归属矩阵
python scripts/main.py matrix --json

# 趋势画像（日均值 + 斜率 + R² + 方向）；P-TMP 必须带 --equipment
python scripts/main.py profile --param-code P-TMP --equipment TQ-026 --days 30 --json

# 原始/聚合序列
python scripts/main.py series --measurement mes_tool_metric --param-code P-HV --equipment PT-011 --days 7 --every 1h --json

# 极值（默认先剔除空转与周日）
python scripts/main.py agg --param-code P-TMP --equipment TQ-026 --days 30 --json

# 量化空转样本污染（同一参数 全样本 vs 生产样本 的极值差）
python scripts/main.py idle-check --param-code P-TMP --equipment TQ-026 --days 30 --json

# 拧紧结果时序：每天点数（用于与 MySQL 交叉核对，不相加）
python scripts/main.py tightening --days 30 --json

# 只读 Flux 直查（拒绝 to()/delete/写入）
python scripts/main.py flux 'from(bucket:"poc_ts") |> range(start: -1h) |> limit(n: 5)' --json

# 口径自检（P-TMP 双语义 / param_code 数 / 空转比例 / tag 缺失）
python scripts/main.py check --json
```

## 四、拿到结果后的写法

- 必须写清 **measurement + tag 过滤 + 时间窗 + 是否剔除空转**。
- 趋势结论要带 R²；`R² < 0.3` 时只能说"看不出趋势"，不能说"平稳"。
- 与 MySQL 并列时用"两个投影"，并明确写出"未相加"。
