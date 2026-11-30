# Flux 常用写法（InfluxDB 2.1.1 OSS · 长城压铸实测）

> 本文所有片段都在本机 `influxdb 2.1.1 OSS` + `changcheng_line_ts` 上跑通过。
> 复制前请确认：bucket = `changcheng_line_ts`，主表 = `equipment_ts`，
> tag = `deviceId / paramCode / dataType`，取值 field = `paramValue`。

## 0. 五条铁律

| # | 铁律 | 违反后果 |
|---|---|---|
| 1 | `range(start:)` **只传 RFC3339 字符串** | 传整数纳秒（如 `1785513600000`）→ **静默返回 0 行**，不报错 |
| 2 | 跨 series 合并（`group()` / `sum()` / `sort()`）前先锁定**单一 `_field`** | `schema collision: cannot group integer and string types together` |
| 3 | `min()/max()` **不能**聚合 `_time` | 报错或拿到垃圾值；取首末点用 `sort + limit` |
| 4 | 时间算术用 `experimental.subDuration()` | `date.sub` 在 2.1.1 不存在 |
| 5 | 不用 `schema.measurementTagKeys` / `measurementFieldKeys` | 2.1.1 上返回空，用 `keys()` / `distinct(column:"_field")` |

---

## 1. 时间范围

```flux
// 相对时间（推荐给交互式查询）
from(bucket: "changcheng_line_ts") |> range(start: -24h)
from(bucket: "changcheng_line_ts") |> range(start: -7d)

// 绝对时间：必须 RFC3339，带时区偏移
from(bucket: "changcheng_line_ts")
  |> range(start: 2026-08-01T00:00:00+08:00, stop: 2026-08-02T00:00:00+08:00)

// ❌ 下面这种在 2.1.1 上不报错但返回 0 行
from(bucket: "changcheng_line_ts") |> range(start: 1785513600000)
```

> 脚本里别手写时间字符串：`cc_influx_client.to_rfc3339()` 已经把
> `-24h` / `2026-08-01` / `2026-08-01 08:00:00` / 13 位毫秒时间戳
> 统一规范成 RFC3339。

---

## 2. 单点位原始值

```flux
from(bucket: "changcheng_line_ts")
  |> range(start: -24h)
  |> filter(fn: (r) => r._measurement == "equipment_ts"
                    and r.deviceId == "SP-YZ-JQ0443"
                    and r.paramCode == "PW_T_CYC"
                    and r._field == "paramValue")
  |> sort(columns: ["_time"])
```

**为什么一定要带 `r._field == "paramValue"`**：一个数据点在 Flux 里是 4 条记录
（`paramValue` / `batchId` / `arriveLagMs` / `shift`）。不加 field 过滤会拿到
4 倍行数，而且 `batchId` 是字符串、`arriveLagMs` 是整数，混在一起聚合直接报错。

想同时看这四个字段，就看 4 条记录（`keep(columns: ["_time","_field","_value"])`），
或者按 `_ts` 在客户端做透视（`query_equipment_ts.py raw --with-fields` 就是这么干的）。

---

## 3. 窗口聚合

```flux
from(bucket: "changcheng_line_ts")
  |> range(start: 2026-08-01T00:00:00+08:00, stop: 2026-08-02T00:00:00+08:00)
  |> filter(fn: (r) => r._measurement == "equipment_ts"
                    and r.paramCode == "AT_P_NACC_A1"
                    and r._field == "paramValue")
  |> aggregateWindow(every: 5m, fn: mean, createEmpty: false, timeSrc: "_start")
```

* `timeSrc: "_start"` —— 默认是 `_stop`，会把 `_time` 记成窗口**结束**时刻，
  和原始表按分钟对齐时整体偏移一个窗口。本项目统一用 `_start`。
* `createEmpty: false` —— 没数据的窗口直接不出现，避免用 0/`null` 假装有数据。
* 想看到「有窗口但没数据」才设 `createEmpty: true`（会得到 `null`）。

---

## 4. 取首末时间（不要用 min/max）

```flux
// 最早一个数据点
from(bucket: "changcheng_line_ts")
  |> range(start: 0)
  |> filter(fn: (r) => r._measurement == "equipment_ts" and r._field == "paramValue")
  |> group()                                   // 打散成单组，才能跨 series 比较
  |> sort(columns: ["_time"])
  |> limit(n: 1)

// 最新一个数据点
from(bucket: "changcheng_line_ts")
  |> range(start: 0)
  |> filter(fn: (r) => r._measurement == "equipment_ts" and r._field == "paramValue")
  |> group()
  |> sort(columns: ["_time"], desc: true)
  |> limit(n: 1)
```

`first()` / `last()` 是**按 group 逐 series 各出一条**，想拿全局首末必须先 `group()`。

---

## 5. 总行数

```flux
from(bucket: "changcheng_line_ts")
  |> range(start: 0)
  |> filter(fn: (r) => r._measurement == "equipment_ts" and r._field == "paramValue")
  |> count()
  |> keep(columns: ["_value"])
  |> group()
  |> sum()
  |> keep(columns: ["_value"])
```

顺序不能改：`count()` 逐 series 出数 → `keep` 甩掉 `float/int/string` 混杂列
→ `group()` 合成一组 → `sum()` 汇总。当前应为 **208,527**。

---

## 6. 列出所有 series

```flux
from(bucket: "changcheng_line_ts")
  |> range(start: 0)
  |> filter(fn: (r) => r._measurement == "equipment_ts" and r._field == "paramValue")
  |> group(columns: ["deviceId", "paramCode", "dataType"])
  |> count()
  |> keep(columns: ["deviceId", "paramCode", "dataType", "_value"])
```

当前应为 **75** 个（78 个点位里 3 个全天无效的点位没有任何 `paramValue` 写入）。

---

## 7. 探测 tag / field 键（`schema.*` 的替代）

```flux
// tag 键
from(bucket: "changcheng_line_ts")
  |> range(start: 0)
  |> filter(fn: (r) => r._measurement == "equipment_ts")
  |> keys()
  |> keep(columns: ["_value"])

// field 名（必须先把 group() 打散，否则每个 series 各出一行重复值）
from(bucket: "changcheng_line_ts")
  |> range(start: 0)
  |> filter(fn: (r) => r._measurement == "equipment_ts")
  |> keep(columns: ["_field"])
  |> group()
  |> distinct(column: "_field")
  |> keep(columns: ["_value"])
```

`keys()` 结果里会混进 `_field/_measurement/_start/_stop/_time/_value` 等标准列，
真正的 tag 是 `{dataType, deviceId, paramCode}`。

---

## 8. 为什么查不到 `foam_line_data` 的数据

`from(bucket: "…")` 指错桶会直接空结果。本项目只写两个桶：

| bucket | measurement | 说明 |
|---|---|---|
| `changcheng_line_ts` | `equipment_ts` | 原始长表 |
| `changcheng_line_ts` | `equipment_ts_reject` | 拒收审计表 |
| `changcheng_line_ts_1m` | `equipment_ts_1m` | 1 分钟降采样（**只有 8 个高频 series**） |

`equipment_status` / `equipment_alarm` 已定义但 **0 行**，不要指望能查到。

---

## 9. 时间算术

```flux
import "experimental"
import "date"

// 减 3 分钟
experimental.subDuration(d: 3m, from: now())

// now() 向下取整到 1 分钟
date.truncate(t: now(), unit: 1m)
```

`date.sub()` 在 2.1.1 不存在；`time(v: now()) - 3m` 也不合法。

---

## 10. 按班次过滤（shift 是 field）

`shift` 是 field 不是 tag，所以不能写 `r.shift == "A"` 直接过滤（那需要先
`map()` 出来）。正确做法：

```flux
import "date"

from(bucket: "changcheng_line_ts")
  |> range(start: 2026-08-01T00:00:00+08:00, stop: 2026-08-02T00:00:00+08:00)
  |> filter(fn: (r) => r._measurement == "equipment_ts"
                    and r.paramCode == "PW_T_CYC"
                    and r._field == "paramValue")
  |> map(fn: (r) => ({r with shift:
       if (hour(t: r._time, location: {zone: "Asia/Shanghai"}) >= 20
           or hour(t: r._time, location: {zone: "Asia/Shanghai"}) < 8)
       then "B" else "A"}))
  |> filter(fn: (r) => r.shift == "A")
```

班次定义：A = 08:00–20:00，B = 20:00–次日 08:00（`conf/cc_thresholds.json`
里的 `shift` 段与 `dict/ts_mapping.json` 一致）。

---

## 11. 常用聚合函数

| 需求 | 写法 |
|---|---|
| 均值 / 极值 | `aggregateWindow(every: 5m, fn: mean)` |
| 标准差 | `fn: stddev` |
| 分位数 | `|> quantile(q: 0.95, method: "estimate_tdigest")` |
| 变化率 | `|> derivative(unit: 1s, nonNegative: false)` |
| 差分 | `|> difference(nonNegative: false)` |
| 滑动均值 | `|> timedMovingAverage(every: 1m, period: 5m)` |
| 缺数据检测 | `|> aggregateWindow(every: 1m, fn: count, createEmpty: true)` |

> `derivative()` / `difference()` 跨 series 会产生无意义结果，别忘 `group(columns:["deviceId","paramCode"])`。
> 另外 `shift` 作为 field（而不是 tag）正是为了让 `derivative()` 不在 20:00 换班处断流。

---

## 12. 走脚本，别手写

```bash
# 连通性
python3 scripts/cc_influx_client.py --check

# 结构（3 tag 断言 / 保留表空表检查）
python3 scripts/query_equipment_ts.py schema

# 原始点 / 窗口聚合 / 降采样 / 最新值 / series
python3 scripts/query_equipment_ts.py raw    --device SP-YZ-JQ0443 --param PW_T_CYC --start 2026-08-01 --stop 2026-08-02
python3 scripts/query_equipment_ts.py agg    --param AT_P_NACC_A1 --start 2026-08-01 --stop 2026-08-02 --window 1h
python3 scripts/query_equipment_ts.py rollup --param AT_P_NACC_A1 --start 2026-08-01 --stop 2026-08-02
python3 scripts/query_equipment_ts.py latest --start 2026-08-01 --stop 2026-08-02
python3 scripts/query_equipment_ts.py series

# 任意 Flux（只读）
python3 scripts/cc_influx_client.py --flux 'from(bucket:"changcheng_line_ts") |> range(start:-1d) |> limit(n:3)'
```

脚本会自动加上单位/量程/恒定值告警 —— 手写 Flux 拿不到这些提醒，容易得出
「单位是 bar」「没有超标」这类没有依据的结论。
