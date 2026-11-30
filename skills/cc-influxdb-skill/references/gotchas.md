# 踩坑清单（长城压铸时序库）

> 每条都是在本机实测踩出来的。做任何分析前先扫一眼，能省掉大部分「看起来有结论
> 其实是幻觉」的问题。

## A. 一眼速查

| # | 坑 | 症状 | 正确姿势 |
|---|---|---|---|
| 1 | 数据只有 **1 天** | `range(start: -24h)` 返回 0 行 | 数据在 `2026-08-01`，系统当前时间是 2026-11；一律显式给 `--start/--stop` |
| 2 | `unit` 全部为 `null` | 数值 + 自己脑补的单位 | 结论里**不写单位**；要写就注明「单位待现场确认」 |
| 3 | 53 个点位全天恒定 | 「未检出异常」被当成设备正常 | 恒定点位直接跳过统计，输出 `SKIP` 而不是 `0 异常` |
| 4 | 3 个点位全是无效哨兵 | 均值算出 `-1e7` | `VACU2_V_VAC_I` / `VI2_P_VAC_MIN` / `VI_V_EVAC` 不可用 |
| 5 | `equipment_status` / `equipment_alarm` 是**空表** | OEE 可用率、报警 Top-N 编不出来 | 显式声明「缺少状态/报警信号」，不得用循环时间冒充 |
| 6 | 降采样表只覆盖 **9 / 78** 个 series | `rollup` 查慢点位返回空 | 慢采样点直接 `agg --window` 查原始表 |
| 7 | `shift` 是 field 不是 tag | Flux 里 `r.shift == "A"` 过滤不到 | 先 `map()` 出现算班次，再 `filter` |
| 8 | 整数纳秒 `range` 静默失效 | 查询不报错但永远 0 行 | 时间一律 RFC3339 |
| 9 | 跨 field 做 `group()/sum()` 报 schema collision | `cannot group integer and string types together` | 先锁定单一 `_field` |
| 10 | `PW_F_LCTR` 量纲明显错误 | 锁模力 2.21e7（kN 不可能） | 该点位异常检测默认关闭，只做展示 |
| 11 | 源 CSV 不按时间排序 | 直接 `head` 看不出趋势 | 时序一律以 InfluxDB 里的 `_time` 排序为准 |
| 12 | `errorValue` 才是真值 | 用 `pValue` 会有精度/一致性问题 | 库里写的已经是 `errorValue`（缺失才回退 `pValue`），别再去找 `pValue` |

---

## B. 逐条说明

### 1. 数据只有一天，且「现在」不是那一天

库里全部数据落在 **2026-08-01 00:00:01 → 2026-08-01 23:59:58**（208,527 个点，
约 24.0 小时）。而系统当前时间是 **2026-11-03**。

所以：

* `range(start: -24h)` / `--start -24h` → **0 行**，不是「没有数据」而是「时间不对」；
* 任何「最近一周/最近一月」的结论都不成立，只能做**单日横截面 + 日内时间序列**分析；
* 脚本报「0 行」时，第一个要怀疑的就是时间窗，而不是数据缺失。

### 2. 单位、量程、含义全都没有

| 字段 | 现状 | 影响 |
|---|---|---|
| `unit` | 78 个点位全部 `null`（64 个给了 `unit_candidate` 候选） | 不得宣称任何单位 |
| `lsl` / `usl` / `target` | 全部 `null`（`limit_source: pending`） | **不得判定「超标/合格」**，Cpk 算不出来 |
| `meaning` | 等于源 `property_name`，`meaning_confirmed: false` | 引用含义要注明「按属性名推测」 |

`unit_candidate` 只是**推断候选**（如「蓄能器压力」→ `bar`，依据是中文物理量
`pressure`），**不是**确认值。`effective_unit()["confirmed"]` 为 `False` 时，
报告里的单位列会显示 `unit-unconfirmed`，这是有意为之。

> 特别注意真空度类点位（`PW_P_VACC1/2`、`VI_P_ATM`、`VI_*`）：候选单位是
> 空 → bar 的换算差 1000 倍，**候选值为 `null`**。不要自己补。

### 3. 53 个点位全天恒定，3 个点位全天无有效值

`valueMode` 分布：

| valueMode | 数量 | 含义 | 能不能做统计 |
|---|---|---|---|
| `periodic_3s` / `periodic_59s` / `periodic_60s` | 14 | 周期性采样 | ✅ 可以 |
| `event_driven` | 8 | 事件触发采样 | ✅ 可以（注意时间戳不均匀） |
| `constant_measurement` | 53 | 全天只有一个值 | ❌ 波动/异常无意义 |
| `all_invalid` | 3 | 全天都是 `-1e7` 哨兵 | ❌ 数据本身无效 |

> ⚠️ **v2 修正（2026-11-03）**：早期版本这里写的是 `periodic_49.5s` / `periodic_40.5s`
> / `periodic_51s` / `periodic_59.5s` / `periodic_9s`。那些**不是真实采样周期**，而是
> `build_dictionary.py` 的一个缺陷：对已排序时间戳做相邻差分得到的 `gaps` **不是升序**
> （`[0,10,13] → [10,3]`），而 `percentile()` 要求入参已排序，导致 p50/p95 失真
> （症状：p95 < p50）。已修为 `gaps = sorted(...)`，正确值是干净的一分钟整：
> `PW_T_CYC` / `PW_T_SUM` / `PW_V_CF` / `PW_P_IMR0` / `PW_F_LCTR` / `PW_P_IMMAX` /
> `RE_S_TRVP_I` / `D0000092` = `periodic_60s`，`PW_L_B` / `PW_V_MA_I` = `periodic_59s`。
> 若你看到 49.5s 之类的数字，说明词典是旧版，重跑
> `python3 mqtt_project/build_dictionary.py --emit-doc --emit-pending` 即可。
>
> `AT_P_NACC_A1` 被标成 `event_driven` 是因为它 p95=6s（偶发丢帧让双向离散度到了 2.0），
> **实际就是 3s 采样**；`AT_P_NMUL_A` 同为 3s 且 p95=3s，才保住 `periodic_3s` 标签。
> 标签只是描述，不影响可用性判定。

`all_invalid` 的 3 个点位（`dict/point_dictionary.json` 确认）：

```
VACU2_V_VAC_I
VI2_P_VAC_MIN
VI_V_EVAC
```

它们对应 `equipment_ts_reject` 里的 3 × 1,440 = **4,320** 行拒收记录。

**这条最容易出事**：恒定点位跑异常检测会得到「0 个异常」，看起来像「设备很稳」，
实际上是「这个传感器一整天没动过」。所以 `guard()` 判定 `skip=True` 时，
结论必须写「⏭️ 跳过（全天恒定）」，不能写「正常」。

### 4. 拒收表不是垃圾，是审计凭证

```
equipment_ts        208,527 行  ← paramValue 计数
equipment_ts_reject   4,320 行  ← 3 个 all_invalid 点位 × 1,440 分钟
合计 = 212,847 行 = 源 CSV 的数据行数 ✓
```

任何「数据完整性」核查都必须两边一起看，否则会漏掉 4,320 行。

源 CSV 里有 **74,816 行（35.15%）`errorValue != pValue`** —— 这正是选 `errorValue`
的理由，写库时已经按 `errorValue` 写（缺失才回退 `pValue`），查库不需要再关心。

### 5. 没有设备状态流，也没有报警流

`equipment_status`（运行/待机/停机/故障）与 `equipment_alarm`（报警码/等级）两张表
**schema 已定义、当前 0 行**。阻塞原因是源 CSV 里没有状态列、没有报警码列，
`errorFlag` 恒为 `'0'`。

后果：

* **OEE 的 Availability 算不出来**。若用「`PW_T_CYC > 0`」当代理，必须在报告里
  标注这是 **proxy（推断值）**，不是真实状态流；
* Performance 只能用循环时间代理，Quality 完全没有数据（没有 NG 数、没有合格判定）；
* 报警 Top-N / MTBF / 首件故障定位 一律不可做。

`conf/cc_thresholds.json` 的 `cycle_time.oee.readiness` 已经把这三项标成
`partial` / `blocked` / `blocked`，别绕过它自己编。

### 6. 降采样表只覆盖高频点位

`changcheng_line_ts_1m/equipment_ts_1m` 里只有 **9 个 series**（12,942 行/天）：

```
SP-YZ-JQ0443  AT_P_NACC_A1   AT_P_NMUL_A   RE_S_I_A
SP-YZ-JQ0648  A_AXIS_LOAD    FEED_RATE     S_AXIS_LOAD
              X_AXIS_LOAD    Y_AXIS_LOAD   Z_AXIS_LOAD
```

筛选条件是「采样间隔 ≤ 30s」（`create_downsample_tasks.py --max-interval-ms 30000`）。
`PW_T_CYC`（**1 分钟一点**）等慢采样点**不在里面** —— 1 分钟降采样对它们本来也没有增益，
直接对原始表 `aggregateWindow` 即可。

⚠️ **白名单是会变的**：v2（2026-11-03）修正 `build_dictionary.py` 的间隔分位数之后，
白名单从 8 条变成 9 条（`PW_V_MA_I` 出、`S_AXIS_LOAD` / `X_AXIS_LOAD` 进）。
改完白名单**必须**同时做两件事，否则表里会残留旧 series：

1. `create_downsample_tasks.py --delete` 删旧任务 → `--apply --backfill-from ... --backfill-to ...` 重建 + 回补；
2. 用 `delete_data.py` 把旧白名单残留的行按 `--param` 删掉（实测残留过 960 行 `PW_V_MA_I`）。

`dq_report.py` 的 C11 会把「表里 series 集合」和 `tmp/downsample_plan.json` 的计划集合
逐条比对，残留会直接判 **FAIL**。另外 Task 只回溯它被创建之后的时段，更早历史需要手工回补。

### 7. `shift` 是 field，这一条动了会连锁崩

如果在 Flux 里写 `|> filter(fn: (r) => r.shift == "A")` 会查不到 —— `shift` 在库里是
field，需要先 `map(fn: (r) => ({r with shift: ...}))` 现算。

设计上把 `shift` 放 field 的原因：当 tag 会把 78 条序列拆成 156 条，
`derivative()` / `difference()` 会在 20:00 换班处断流，而且改班次规则要回刷全部历史。

**同理**：`deviceName` / `lineCode` / `workshop` 也**不是 tag**，需要时从
`dict/device_dictionary.json` 按 `deviceId` join。

### 8. InfluxDB 2.1.1 的 Flux 陷阱

| 陷阱 | 现象 | 正确写法 |
|---|---|---|
| 整数时间戳 | `range(start: 1785513600000)` → **0 行，不报错** | RFC3339 字符串 |
| `schema.measurementTagKeys` | 返回空 | `keys() \|> keep(columns:["_value"])` |
| `schema.measurementFieldKeys` | 返回空 | `distinct(column: "_field")` |
| `min()/max()` 聚合 `_time` | 报错 | `group() \|> sort \|> limit(n:1)` |
| `date.sub` | 不存在 | `experimental.subDuration(d:…, from:…)` |
| `aggregateWindow` 的 `timeSrc` | 默认 `_stop`，时间整体偏一个窗口 | 显式 `timeSrc: "_start"` |
| `first()/last()` | 逐 series 各一条 | 先 `group()` 成单组 |
| `group()` 混合 field 类型 | `schema collision: cannot group integer and string types together` | 先锁定单一 `_field` |
| `distinct` 前不 `group()` | 每个 series 各出一行 | `keep(columns:[…]) \|> group() \|> distinct(…)` |
| 整数列做 `quantile()/mean()` | `unsupported aggregate column type int` | 先 `\|> toFloat()` |
| `max()` / `min()` 当普通聚合用 | 返回的是「`_value` 最大那一行」，其它列跟着这行走 | 先 `keep(columns:[…, "x"])` 再 `max(column: "x")` |
| `distinct(column:"_time")` 后 `count()` | `unsupported aggregate column type time` | 取回窗口起点后在 Python 里数行数 |
| `delete_api().delete(predicate=…)` 传 Flux 表达式 | `invalid operator "." at position: 1` | 传 **delete predicate**：`_measurement="x" AND paramCode="Y"`，不能带 `r.` 和 `==` |

### 8.5 删除：预演数字必须是真数字

`delete_data.py` 早先把 `_field == "paramValue"` 写死在计数里。对降采样表
（字段是 `paramMean` / `sampleCount`）它永远报「命中 0 行」——**预演骗人**，
真按 `--yes` 执行却会把整段删掉。

现在改为按 measurement 自动探测主字段（`paramValue` → `rawValue` → 第一个数值 field），
预演行里会写明用的是哪个字段：`命中(paramMean) 960 行`。
看到 `命中(?)` 就说明字段没探测到，**此时不要加 `--yes`**。

### 9. `PW_F_LCTR`（锁模力）取值明显有量纲问题

观测范围 `0 ~ 2.21e7`。以 kN 为单位的锁模力不可能是这个量级（2.21e7 kN ≈ 220 万吨力）。
说明源侧单位/量纲标定有问题。

处置：`conf/cc_thresholds.json` 里该点 `anomaly` 已**默认关闭**，只做展示与趋势参考，
不参与异常判定；任何推论都要带「量纲待确认」的限定。

### 10. 凭证与权限

* token 只从 `conf/ts_sink.json` 或环境变量 `CC_INFLUXDB_TOKEN` 读，**任何脚本里都不许写死**；
* 打印一律走 `cc_env.redact()`（输出形如 `********…SA== (len=88)`）；
* 只读分析用只读 token 就够；`delete_data.py` / `manage_bucket.py --delete`
  需要写权限，运行前先确认你有权限做这件事。

### 11. 环境变量覆盖顺序

`conf/ts_sink.json` 里的 `envOverride` 映射会把环境变量覆盖到配置上：

| 配置项 | 环境变量 |
|---|---|
| `influxdb.url` | `CC_INFLUXDB_URL` |
| `influxdb.token` | `CC_INFLUXDB_TOKEN` |
| `influxdb.org` | `CC_INFLUXDB_ORG` |
| `influxdb.bucket` | `CC_INFLUXDB_BUCKET` |
| `influxdb.measurement` | `CC_INFLUXDB_MEASUREMENT` |
| `mqtt.*` | `CC_MQTT_*` |

**空字符串等于「没设置」**，不会覆盖配置文件里的值 —— 这是刻意的，
避免 `export CC_INFLUXDB_TOKEN=` 把可用配置覆盖成空。

### 12. 别在本目录下生成临时文件

时序 ETL 与 schema 导出脚本都在 `mqtt_project/`，本 `skills/` 目录只放
skill 自带脚本与参考文档；分析产物请落到 `tmp/skills_report/`。
`changcheng_project/bin/` 必须保持为空。
