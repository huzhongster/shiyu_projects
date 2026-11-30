# 长城压铸时序数据字典（参考文档）

> **本文件由脚本生成，请勿手工编辑。**  
> 生成时间：2026-11-03 22:30:44（UTC+8）  
> 生成脚本：`skills/cc-influxdb-skill/scripts/gen_schema_doc.py`  
> 源文件：`skills/cc-influxdb-skill/schema/changcheng_diecast.json`  
> 源 sha256：`1e83c34bf5f8b2be76721c0f977ae87ed53d5d762c55323941d028652ffc87d6`

真相源是长城项目 `dict/` 下的三个 JSON （`changcheng_project/dict/{device_dictionary,point_dictionary,ts_mapping}.json`），schema JSON 与本文档都只是**派生投影**。改口径请改 `dict/`，然后重新导出。

## 1. 概览


| 项目 | 取值 |
|---|---|
| 产线标识 line | changcheng_diecast |
| bucket | changcheng_line_ts |
| 保留天数 | 365 |
| 设备数 | 4 |
| 点位数 | 78 |
| measurement 数 | 4 |


长城汽车压铸车间设备时序数据。单 measurement 长表：measurement=equipment_ts，点位身份 = tag(deviceId, paramCode)，取值统一落在 paramValue。覆盖压铸机 / 加工中心 / 清洗机 / 拧紧机四台设备，数据日期 2026-08-01（北京时间整日）。

> ⚠️ 本 bucket 用**单 measurement 长表**，不是「一工位一 measurement」。所有点位共用 measurement=equipment_ts，靠 tag(deviceId,paramCode) 区分序列。按工位名 filter _measurement 一定查不到数据。

> ⏱️ 写入时间为 collectTime 原始 epoch 毫秒（对应北京时间），InfluxDB 内部按 UTC 存储；Flux 查询北京时间需 range(start:-8h) 或 aggregateWindow(every:1d, offset:-8h)

## 2. 主表 `equipment_ts`

设备时序长表（全部点位共用一张表）

- type：`long_table`
- MQTT 主题：`/topic/cc/diecast/equipment/ts`
- 序列数量：78；设备数量：4
- series key：`deviceId / paramCode / dataType`

### 2.1 Tags


| tag | type | 含义 | 示例 |
|---|---|---|---|
| deviceId | string | 设备唯一编号（源 CSV 的 device_id） | `SP-YZ-JQ0443` |
| paramCode | string | 点位编码（源 CSV 的 pId，统一大写） | `AT_P_NACC_A1` |
| dataType | string | 点位数据类型（由点位定义决定，永不变） | `ANALOG` / `SWITCH` |


### 2.2 Fields


| field | type | 单位 | 含义 |
|---|---|---|---|
| paramValue | float | 见 point_dictionary.unit | 点位取值（源 errorValue 全精度，缺失时回退 pValue） |
| batchId | string | string | 源 CSV 的采集批次号（id 列，非唯一，仅供追溯） |
| arriveLagMs | integer | ms | 采集到到达的延迟（arriveTime - collectTime），用于链路健康度 |
| shift | string | enum | 班次 A/B。**是 field 不是 tag**：进 tag 会把 78 条序列拆成 156 条，使 derivative()/difference() 在换班点断流 |


**可选 field**（不是每个点都写）


| field | type | 含义 |
|---|---|---|
| tsUtc8 | string | 采集时刻文本，格式 yyyy-MM-ddTHH:mm:ss.fffZ；**末尾 Z 表示北京时间（UTC+8），不是 UTC**。**可选 field，默认不写**：它与 _time 只差固定 +8h，写全量约 2.2 GB/年，且字符串不可聚合 |


### 2.3 Join 维度（不是 tag，需要时自己拼）


| 维度 | type | 来源 | 含义 |
|---|---|---|---|
| deviceName | string | dict/device_dictionary.json 由 deviceId join | 设备名称（源 CSV 的 device_name） |
| lineCode | string | dict/device_dictionary.json 由 deviceId join | 产线编号 |
| workshop | string | dict/device_dictionary.json 由 deviceId join | 车间 |
| shift | string | field（已随行写入）+ 查询期可由 _time 现算 | 班次（08:00-20:00 为 A 白班，其余 B 夜班） |


> 这些维度**没有**写进时序库（写进去会让 tag 爆炸且不可修改）。需要时从 `dict/device_dictionary.json` 按 `deviceId` join。

> 📌 **series key 说明**：InfluxDB 的 series key = measurement + 全部 tag 键值对（而非业务上的 deviceId+paramCode 两列）。任何一个 tag 取值变化都会产生新的独立序列，且 tag 不可 UPDATE（改 tag = 删序列重写）。因此 TAG_KEYS 只保留 deviceId/paramCode/dataType 三个永不变的维度；deviceName、lineCode、workshop 从 dict/device_dictionary.json join；shift 用 field 承载。

> 📌 **shift 为什么是 field**：shift 是 field 不是 tag：作为 tag 会把 78 条序列拆成 156 条，使 derivative()/difference() 在 20:00 换班处断流，且改班次规则需回刷全部历史。作为 field 时查询期现算即可，代价仅是与「按班次过滤」相关查询要多一次 map()。

> 🚫 **tag 不可变**：tag 取值不可修改：修改 tag 不会「更新」历史数据，只会产生一条并存的新序列，导致同一测点出现两套数据（pivot 双列、差分为空、SPC 错乱）。需要改 tag 语义时，唯一正确做法是新建 bucket 重新导入。

### 2.4 最小可用查询

```flux
from(bucket:"changcheng_line_ts") |> range(start: -1d) |> filter(fn:(r)=> r._measurement=="equipment_ts" and r.deviceId=="SP-YZ-JQ0443" and r.paramCode=="AT_P_NACC_A1") |> keep(columns:["_time","_field","_value"])
```

### 2.5 查询期现算班次

```flux
|> map(fn: (r) => ({r with shift: if (hour(t: r._time, location: {zone: "Asia/Shanghai"}) >= 20 or hour(t: r._time, location: {zone: "Asia/Shanghai"}) < 8) then "B" else "A"}))
```

## 3. 其余 measurement

### 3.1 `equipment_ts_reject`

- type：`audit`
- 用途：拒绝/异常行（无效哨兵、结构坏行）
- 注意：只看主表会漏掉这 4,320 行；无效率类核查必须同时查 reject 表


| tag | type | 含义 |
|---|---|---|
| deviceId | string | — |
| paramCode | string | — |
| reason | string | 拒绝原因 |



| field | type | 含义 |
|---|---|---|
| rawValue | string | 被拒的原始取值文本 |
| detail | string | 拒绝详情（含 csvLine 定位） |
| shift | string | — |
| batchId | string | — |


### 3.2 `equipment_status`

- type：`reserved`
- status：`reserved_not_ingesting`
- 用途：设备运行状态流 → OEE 可用率 / 停机分析
- 阻塞原因：**源 CSV 无状态/报警列，errorFlag 恒 '0'**
- 补充：stateCode 建议取值 RUN/IDLE/STOP/FAULT/MAINT，需 MES 或 PLC 侧提供


| tag | type | 含义 |
|---|---|---|
| deviceId | string | — |
| stateCode | string | — |



| field | type | 含义 |
|---|---|---|
| durationMs | string | — |
| shift | string | — |


> ⏭️ 该表**当前 0 行**。任何依赖它的分析（OEE 可用率、报警 Top-N、MTBF）都必须显式声明「缺少设备状态/报警信号」，不得用其它指标替代后仍称其为该指标。

### 3.3 `equipment_alarm`

- type：`reserved`
- status：`reserved_not_ingesting`
- 用途：报警事件流 → 报警 Top-N / MTBF / 首件故障定位
- 阻塞原因：**源 CSV 无报警码/报警文本列**
- 补充：alarmCode 需与 MES 报警字典对齐；severity 建议 INFO/WARN/FAULT


| tag | type | 含义 |
|---|---|---|
| deviceId | string | — |
| alarmCode | string | — |



| field | type | 含义 |
|---|---|---|
| alarmText | string | — |
| severity | string | — |
| clearedMs | string | — |
| shift | string | — |


> ⏭️ 该表**当前 0 行**。任何依赖它的分析（OEE 可用率、报警 Top-N、MTBF）都必须显式声明「缺少设备状态/报警信号」，不得用其它指标替代后仍称其为该指标。

## 4. 点位清单

### 4.x `SP-YZ-JQ0443` —— 11#布勒压铸机（59 个点位）


| paramCode | 属性名（推测） | dataType | valueMode | 单位/候选 | 样本数 | 可用于统计 |
|---|---|---|---|---|---|---|
| AT_P_NACC_A1 | 蓄能器压力 | ANALOG | event_driven | bar | 26253 | 是 |
| AT_P_NMUL_A | 增压器压力 | ANALOG | periodic_3s | bar | 28697 | 是 |
| E_V_I3 | 压铸速度第3点速度 3vl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| FK_SW_DFIX | 定模选择冷却 | SWITCH | constant_measurement | — | 1440 | 是 |
| FK_SW_DMOB | 动模选择冷却 | SWITCH | constant_measurement | — | 1440 | 是 |
| PW_F_LCTR | 锁模力 | ANALOG | periodic_60s | kN | 1599 | 是 |
| PW_L_B | 料饼厚度 | ANALOG | periodic_59s | mm | 1962 | 是 |
| PW_P_IMMAX | 增压阶段最大金属压力 | ANALOG | periodic_60s | bar | 1564 | 是 |
| PW_P_IMR0 | tR0结束时的金属压力 | ANALOG | periodic_60s | bar | 1589 | 是 |
| PW_P_VACC1 | 真空1压力 | ANALOG | constant_measurement | — | 1440 | 是 |
| PW_P_VACC2 | 真空2压力 | ANALOG | constant_measurement | — | 1440 | 是 |
| PW_S_PRE | 压缩行程 | ANALOG | periodic_60s | mm | 1494 | 是 |
| PW_TMP_M | 熔炉金属温度 | ANALOG | constant_measurement | °C | 1440 | 是 |
| PW_T_CYC | 循环时间 | ANALOG | periodic_60s | s | 1597 | 是 |
| PW_T_SUM | 总建压时间 | ANALOG | periodic_60s | s | 1591 | 是 |
| PW_V_CF | 压射冲头速度 | ANALOG | periodic_60s | m/s | 1597 | 是 |
| PW_V_MA_I | 金属过内浇口速度 | ANALOG | periodic_59s | m/s | 1875 | 是 |
| RE_P_IMI1 | 最终压力曲线 1PIM | ANALOG | constant_measurement | bar | 1440 | 是 |
| RE_P_IMI2 | 最终压力曲线 2PIM | ANALOG | constant_measurement | bar | 1440 | 是 |
| RE_P_IMI3 | 最终压力曲线 3PIM | ANALOG | constant_measurement | bar | 1440 | 是 |
| RE_P_LIMVP | 转换条件 p Lim v>p | ANALOG | constant_measurement | — | 1440 | 是 |
| RE_S_I1 | 压铸速度第1点位置 1sl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| RE_S_I19 | 压铸速度第19点位置 19sl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| RE_S_I2 | 压铸速度第3点位置 3sl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| RE_S_I3 | 压铸速度第3点位置 3sl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| RE_S_I4 | 压铸速度第4点位置 4sl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| RE_S_I5 | 压铸速度第5点位置 5sl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| RE_S_I6 | 压铸速度第6点位置 6sl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| RE_S_I7 | 压铸速度第7点位置 7sl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| RE_S_I8 | 压铸速度第8点位置 8sl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| RE_S_I9 | 压铸速度第9点位置 9sl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| RE_S_IBR | 压铸速度第br点位置 brsl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| RE_S_I_A | 压射冲头位置 | ANALOG | event_driven | mm | 6019 | 是 |
| RE_S_LIMVP | 行程转换条件 s Lim v>p | ANALOG | constant_measurement | mm | 1440 | 是 |
| RE_S_TRVP_I | 速度压力控制切换 s Tr v>p | ANALOG | periodic_60s | bar | 1525 | 是 |
| RE_TR_VP_I | 速度压力控制切换 Tr v>p | ANALOG | constant_measurement | bar | 1440 | 是 |
| RE_T_I1 | 最终压力曲线 1tl | ANALOG | constant_measurement | bar | 1440 | 是 |
| RE_T_I2 | 最终压力曲线 2tl | ANALOG | constant_measurement | bar | 1440 | 是 |
| RE_T_I3 | 最终压力曲线 3tl | ANALOG | constant_measurement | bar | 1440 | 是 |
| RE_V_I1 | 压铸速度第1点速度 1vl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| RE_V_I2 | 压铸速度第2点速度 2vl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| RE_V_I4 | 压铸速度第4点速度 4vl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| RE_V_I5 | 压铸速度第5点速度 5vl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| RE_V_I6 | 压铸速度第6点速度 6vl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| RE_V_I7 | 压铸速度第7点速度 7vl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| RE_V_I8 | 压铸速度第8点速度 8vl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| RE_V_I9 | 压铸速度第9点速度 9vl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| RE_V_IBR | 压铸速度第br点速度 brvl | ANALOG | constant_measurement | m/s | 1440 | 是 |
| RE_V_LIMVP_V | 速度转换条件 v Lim v>p | ANALOG | constant_measurement | m/s | 1440 | 是 |
| VACU2_V_VAC_I | VACU2抽出容积 | ANALOG | all_invalid | L | 1440 | **否** |
| VI2_P_VAC_MIN | 真空D2-最小真空压力 | ANALOG | all_invalid | — | 1440 | **否** |
| VI_P_ATM | 真空罐值 p Atm a | ANALOG | constant_measurement | — | 1440 | 是 |
| VI_S_VAC_BEGIN | 真空 D1 起动位置 | ANALOG | constant_measurement | — | 1440 | 是 |
| VI_S_VAC_BEGIN1 | 真空1 起动位置 | ANALOG | constant_measurement | — | 1440 | 是 |
| VI_S_VAC_BEGIN2 | 真空 D2 起动位置 | ANALOG | constant_measurement | — | 1440 | 是 |
| VI_S_VAC_END | 真空 D2 停止位置 | ANALOG | constant_measurement | — | 1440 | 是 |
| VI_S_VAC_END1 | 真空1 停止位置 | ANALOG | constant_measurement | — | 1440 | 是 |
| VI_S_VAC_END2 | 真空 D1 停止位置 | ANALOG | constant_measurement | — | 1440 | 是 |
| VI_V_EVAC | 真空值 V evac | ANALOG | all_invalid | — | 1440 | **否** |


> ⏭️ 不可用于统计的点位：`['VACU2_V_VAC_I', 'VI2_P_VAC_MIN', 'VI_V_EVAC']`。它们要么全天恒定、要么全为无效哨兵，**不能**参与波动/异常/趋势判定，也不能因为「没检出异常」就说设备正常。

### 4.x `SP-YZ-JQ0648` —— 加工中心（12 个点位）


| paramCode | 属性名（推测） | dataType | valueMode | 单位/候选 | 样本数 | 可用于统计 |
|---|---|---|---|---|---|---|
| A_AXIS_LOAD | A轴负载百分比 | ANALOG | event_driven | % | 5014 | 是 |
| B_AXIS_LOAD | B轴负载百分比 | ANALOG | constant_measurement | % | 1437 | 是 |
| C_AXIS_LOAD | C轴负载百分比 | ANALOG | constant_measurement | % | 1437 | 是 |
| FEED_OVERRIDE | 进给倍率 | ANALOG | periodic_60s | % | 1438 | 是 |
| FEED_RATE | 当前进给速度 | ANALOG | event_driven | m/s | 11493 | 是 |
| SPINDLE_OVERRIDE | 主轴倍率 | ANALOG | periodic_60s | % | 1438 | 是 |
| SPINDLE_SPEED | 主轴实际转数 | ANALOG | constant_measurement | rpm | 1437 | 是 |
| S_AXIS_LOAD | S轴负载百分比 | ANALOG | event_driven | % | 10502 | 是 |
| W_AXIS_LOAD | W轴负载百分比 | ANALOG | constant_measurement | % | 1437 | 是 |
| X_AXIS_LOAD | X轴负载百分比 | ANALOG | event_driven | % | 6808 | 是 |
| Y_AXIS_LOAD | Y轴负载百分比 | ANALOG | event_driven | % | 6311 | 是 |
| Z_AXIS_LOAD | Z轴负载百分比 | ANALOG | event_driven | % | 10312 | 是 |


### 4.x `SP-YZ-JQ0774` —— 清洗机（4 个点位）


| paramCode | 属性名（推测） | dataType | valueMode | 单位/候选 | 样本数 | 可用于统计 |
|---|---|---|---|---|---|---|
| VB300 | 吹气时间 | ANALOG | constant_measurement | s | 1440 | 是 |
| VB400 | 循环时间 | ANALOG | constant_measurement | s | 1440 | 是 |
| VW600 | 吹气时间实时 | ANALOG | constant_measurement | s | 1440 | 是 |
| VW700 | 循环时间实时 | ANALOG | constant_measurement | s | 1440 | 是 |


### 4.x `SP-YZ-JQ0796` —— 拧紧机（3 个点位）


| paramCode | 属性名（推测） | dataType | valueMode | 单位/候选 | 样本数 | 可用于统计 |
|---|---|---|---|---|---|---|
| D0000092 | 位移 | ANALOG | periodic_60s | mm | 1541 | 是 |
| D0000108 | 力（Z轴度） | ANALOG | constant_measurement | kN | 1440 | 是 |
| D0004144 | 数量 | ANALOG | constant_measurement | 件 | 1440 | 是 |


## 5. 降采样（1 分钟汇总）


| 项目 | 取值 |
|---|---|
| 任务名 | cc_diecast_rollup_1m_mean |
| 源 | equipment_ts（bucket `changcheng_line_ts`） |
| 目标 | equipment_ts_1m（bucket `changcheng_line_ts_1m`） |
| 字段 | paramMean / sampleCount |
| 窗口 / 偏移 | 1m / 30s |
| 筛选策略 | 只聚合 intervalP50 < 30s 的点位；恒定/开关/无效率点位不降采样 |


> ⏱️ aggregateWindow 默认 timeSrc=_stop，会把 _time 记成窗口结束时刻，导致与原始表按分钟对齐时整体偏移一个窗口；本任务显式指定 timeSrc: "_start"，rollup 的 _time == 窗口起点。

> ⏱️ 任务用 date.truncate(t: now(), unit: 1m) 把 now() 向下取整到窗口边界，range 两端因此严格落在窗口边界；不能写 range(start: -task.every)，那会让 aggregateWindow 算出半个窗口并覆盖已算好的值。

> ⚠️ 降采样表**只覆盖高频点位**（采样间隔 ≤ 30s 的那 8 个 series）。慢采样点（如 `PW_T_CYC` 约 49.5s 一点）根本不在里面，查它们要直接对原始表用 `aggregateWindow`。

## 6. 诚实声明（不得越过的红线）

- **unit**：源 CSV 不含工程量纲，全部为 null，另给 unit_candidate 供人工确认
- **limits**：lsl/usl/target 全部为 null，需接入工艺标准表后回填
- **meaning**：meaning 暂等于源 property_name，meaning_confirmed=false

> 这三条意味着：**不要给数值擅自加单位**、**不要判定超标**、**引用含义时注明「按属性名推测」**。

---

*本文档由 `gen_schema_doc.py` 从 schema JSON 生成；源 sha256 见 `references/schema-changcheng_diecast.md.sha256`。*
