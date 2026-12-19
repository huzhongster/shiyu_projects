# 采样 / 降采样 / 插值

## 目录
- [窗口类型概览](#窗口类型概览)
- [INTERVAL 固定窗口降采样](#interval-固定窗口降采样)
- [SLIDING 滑动窗口](#sliding-滑动窗口)
- [FILL 缺失填充](#fill-缺失填充)
- [最新值 LAST / LAST_ROW](#最新值-last--last_row)
- [SAMPLE 均匀采样](#sample-均匀采样)
- [TOP / BOTTOM / TAIL](#top--bottom--tail)
- [TWA 时间加权平均](#twa-时间加权平均)
- [INTERP 指定时间点插值](#interp-指定时间点插值)
- [按设备分区降采样](#按设备分区降采样)
- [其他管道函数](#其他管道函数)
- [采样选型建议](#采样选型建议)

## 窗口类型概览

| 窗口 | 关键字 | 用途 |
| --- | --- | --- |
| 翻转时间窗口 | `INTERVAL(t)` | 等周期、不重叠的降采样（最常用） |
| 滑动时间窗口 | `INTERVAL(t) SLIDING(s)` | 窗口重叠、平滑统计 |
| 会话窗口 | `SESSION(ts, gap)` | 按数据间隔分段 |
| 状态窗口 | `STATE_WINDOW(state)` | 按状态值持续区间分段 |
| 计数窗口 | `COUNT_WINDOW(n[, slide])` | 按行数划分窗口 |

窗口内可用伪列：`_wstart`（窗口起点）、`_wend`（窗口终点）、`_wduration`（时长）。

## INTERVAL 固定窗口降采样

```sql
-- 每 5 秒一个窗口
SELECT _wstart, COUNT(*), AVG(current), MAX(voltage)
FROM meters
WHERE ts >= '2026-09-28 10:00:00' AND ts < '2026-09-28 10:01:00'
INTERVAL(5s);

-- 每分钟 / 每小时 / 每天
SELECT _wstart, AVG(current) FROM meters INTERVAL(1m);
SELECT _wstart, AVG(current) FROM meters INTERVAL(1h);
SELECT _wstart, AVG(current) FROM meters INTERVAL(1d);
```

时间单位：`b`纳秒/`u`微秒/`a`毫秒/`s`秒/`m`分/`h`时/`d`天/`w`周；自然单位 `n`月、`y`年（按自然日历对齐）。

> 窗口查询务必在 WHERE 中限定时间范围；无数据的窗口默认不输出（用 FILL 可补齐）。

## SLIDING 滑动窗口

```sql
-- 窗口 1 分钟，每 30 秒滑动（窗口重叠 50%）
SELECT _wstart, _wend, AVG(current)
FROM meters
WHERE ts >= '2026-09-28 10:00:00' AND ts < '2026-09-28 10:10:00'
INTERVAL(1m) SLIDING(30s);
```

`SLIDING` 必须 ≤ `INTERVAL`；省略时默认等于 INTERVAL（即翻转窗口）。

## FILL 缺失填充

与 INTERVAL / INTERP / EXTERNAL_WINDOW 搭配：

```sql
SELECT _wstart, AVG(current)
FROM meters
WHERE ts >= '...' AND ts < '...'
INTERVAL(1s) FILL(PREV);
```

| 模式 | 含义 | 示例 |
| --- | --- | --- |
| `NONE` | 不填充（默认） | `FILL(NONE)` |
| `NULL` / `NULL_F` | 填 NULL（`_F` 为强制） | `FILL(NULL)` |
| `VALUE` / `VALUE_F` | 固定值，多列分别给值 | `FILL(VALUE, 0)` / `FILL(VALUE, 0, 0)` |
| `PREV` | 前一个有效值 | `FILL(PREV)` |
| `NEXT` | 后一个有效值 | `FILL(NEXT)` |
| `NEAR` | 最近的有效值（仅 INTERP） | `FILL(NEAR)` |
| `LINEAR` | 线性插值 | `FILL(LINEAR)` |

注意：
- 整个时间范围内若无任何数据，FILL 不生效、结果为空。
- `FILL(PREV)` 具有连续性：仅首条非空则后续全部填该值。
- 可用 `SURROUND(t, fillvals...)` 限制 PREV/NEXT 的查找范围。

## 最新值 LAST / LAST_ROW

```sql
-- 全局：LAST 取最后“非 NULL”值；LAST_ROW 取物理最后一条
SELECT LAST_ROW(ts), LAST_ROW(current) FROM meters;
SELECT LAST(current), FIRST(current) FROM meters;

-- 返回全部列
SELECT LAST_ROW(*) FROM meters;

-- 每个设备最新一条（实时大屏）：PARTITION BY TBNAME
SELECT TBNAME, LAST_ROW(ts), LAST_ROW(current), location
FROM meters PARTITION BY TBNAME;

-- 按标签圈定范围的最新值
SELECT LAST_ROW(voltage) FROM meters WHERE location = 'Shanghai';
```

区别：`LAST` 忽略 NULL（最后一个非空值）；`LAST_ROW` 返回最后一条记录（即使含 NULL）。超级表中时间戳并列最大时可能随机返回一条。

## SAMPLE 均匀采样

```sql
-- 从数据中均匀取 k 个采样值（1 ≤ k ≤ 1000）
SELECT SAMPLE(current, 10) FROM meters;
```

`SAMPLE` 返回的是原始数据点（含其时间戳），适合在不做聚合的情况下“抽稀”查看曲线。

## TOP / BOTTOM / TAIL

```sql
SELECT ts, TOP(current, 3) FROM meters;     -- 值最大的 3 条（含时间戳）
SELECT ts, BOTTOM(voltage, 3) FROM meters;  -- 值最小的 3 条
SELECT ts, TAIL(current, 3) FROM meters;    -- 最后 3 条
SELECT TAIL(current, 3, 5) FROM meters;     -- 跳过最后 5 条，再取 3 条
```

- `TOP/BOTTOM` 的 k：1~100；`TAIL` 的 k 与 offset：0~100；
- `TAIL(k, offset)` 等价于 `ORDER BY ts DESC LIMIT k OFFSET offset`；
- `TOP` 不支持 FILL。

## TWA 时间加权平均

```sql
-- 按时间间隔加权的平均值（比简单 AVG 更能代表区间内的真实水平）
SELECT TWA(current)
FROM meters
WHERE ts >= '2026-09-28 10:00:00' AND ts < '2026-09-28 11:00:00';
```

要求数据按时间有序；乱序会使权重失真（可在子查询中 ORDER BY）。

## INTERP 指定时间点插值

`INTERP` 在指定时间断面取值或插值，必须配合 `RANGE` / `EVERY` / `FILL`，且不能与窗口/分组子句混用。

```sql
-- 0~9 秒每秒一个结果，缺口线性插值
SELECT _irowts, INTERP(current)
FROM meters
RANGE('2026-09-28 10:00:00', '2026-09-28 10:00:09')
EVERY(1s) FILL(LINEAR);

-- 单个时间点插值（EVERY 可省略）
SELECT INTERP(current)
FROM meters
RANGE('2026-09-28 10:00:05') FILL(PREV);
```

- `_irowts` 返回插值点时间戳；`_isfilled` 标识是否为插值结果；
- `INTERP(current, 1)` 第二参数为 1 时忽略 NULL；
- 作用于超级表会合并所有子表；可 `PARTITION BY TBNAME` 规约到每条时间线。

INTERVAL 与 INTERP 的差异：
- `INTERVAL` 是窗口**聚合**（每窗口出统计值）；
- `INTERP` 是在**指定时间点**取值/插值（输出时间网格由 RANGE/EVERY 决定）。

## 按设备分区降采样

```sql
SELECT TBNAME, _wstart, AVG(current)
FROM meters
WHERE ts >= '2026-09-28 10:00:00' AND ts < '2026-09-28 10:10:00'
PARTITION BY TBNAME
INTERVAL(1m);
```

## 其他管道函数

| 函数 | 作用 |
| --- | --- |
| `DIFF(col)` | 与前一有效行的差值 |
| `DERIVATIVE(col, 1s, ignore_neg)` | 单位时间变化率（可忽略负值） |
| `CSUM(col)` | 累计和 |
| `MAVG(col, k)` | k 点移动平均 |
| `LAG(col, n[, default])` / `LEAD(col, n[, default])` | 前/后第 n 行值 |
| `UNIQUE(col)` | 去重，返回各唯一值对应行 |
| `STATECOUNT / STATEDURATION` | 满足条件的状态计数/时长 |

```sql
SELECT _rowts, current, DIFF(current) AS d, MAVG(current, 3) AS m FROM d1001;
```

## 采样选型建议

| 需求 | 推荐 |
| --- | --- |
| 报表/看板按分钟、小时统计 | `INTERVAL` + `AVG/MAX/...`（+ `FILL`） |
| 曲线平滑、重叠窗口 | `INTERVAL + SLIDING` |
| 设备实时最新状态 | `LAST_ROW` + `PARTITION BY TBNAME` |
| 不聚合，仅抽稀若干点画图 | `SAMPLE(col, k)` |
| 取最大/最小若干条 | `TOP / BOTTOM` |
| 在任意指定时刻估算数值 | `INTERP + RANGE/EVERY/FILL` |
| 区间真实平均（采样不均匀） | `TWA` |
| 每设备分别降采样 | `PARTITION BY TBNAME INTERVAL(...)` |
