# 查询数据（读数 / 取数）

## 目录
- [取数接口对比](#取数接口对比)
- [结果集特性（重要）](#结果集特性重要)
- [按时间范围取数](#按时间范围取数)
- [按条件取数](#按条件取数)
- [排序与取最新 N 条](#排序与取最新-n-条)
- [分页](#分页)
- [聚合查询](#聚合查询)
- [分组：GROUP BY / PARTITION BY](#分组group-by--partition-by)
- [HAVING 过滤](#having-过滤)
- [JOIN](#join)
- [CASE WHEN 与类型转换](#case-when-与类型转换)
- [常用时间与字符串函数](#常用时间与字符串函数)
- [子查询](#子查询)
- [JSON 标签查询（3.4.x 实测）](#json-标签查询34x-实测)
- [返回类型说明（taosws 实测）](#返回类型说明taosws-实测)
- [注意事项](#注意事项)

## 取数接口对比

| 接口 | 返回 | 适用 |
| --- | --- | --- |
| `conn.query(sql)` | `TaosResult`（一次性迭代器） | 流式遍历、需要字段元信息 |
| `c.query_tuples(sql)` | `list[tuple]` | 直接取值 |
| `c.query_dicts(sql)` | `list[dict]` | 按列名访问 |
| `c.query_df(sql)` | `pandas.DataFrame` | 数据分析 |
| 游标 `fetchone/fetchmany/fetchall` | tuple | PEP 249 风格、分批拉取 |

底层游标用法：

```python
cur = conn.cursor()
cur.execute("SELECT ts, current FROM meters")
cur.description          # 列描述（name, type_code, ...）
row = cur.fetchone()
batch = cur.fetchmany(100)
allrows = cur.fetchall()
dicts = cur.fetch_all_into_dict()
cur.close()
```

## 结果集特性（重要）

- `TaosResult` 同时实现了 `__iter__` / `__next__`，是**一次性迭代器**：遍历（或转 DataFrame）后即被消费完，不能再读第二次。
- `fields` 与 `field_count` 是**属性（不需要括号）**；每个 field 有 `.name` / `.type` / `.bytes`。

```python
res = conn.query("SELECT * FROM meters")
columns = [f.name for f in res.fields]   # fields 是属性
# total = res.field_count               # 属性
rows = list(res)                        # 先物化，再复用
import pandas as pd
df = pd.DataFrame(rows, columns=columns)
```

> 常见错误：先 `for row in res` 打印，再 `pd.DataFrame(res)` —— 第二次为空。请先 `list(res)` 物化，或重新查询。封装 `query_df` 已正确处理。

## 按时间范围取数

```sql
-- 推荐：左闭右开 [start, end)
SELECT * FROM meters
WHERE ts >= '2026-09-28 10:00:00.000'
  AND ts <  '2026-09-28 11:00:00.000';

-- BETWEEN：含两端
SELECT * FROM meters
WHERE ts BETWEEN '2026-09-28 10:00:00' AND '2026-09-28 10:30:00';

-- 相对时间：最近 1 小时 / 最近 10 分钟 / 最近 7 天
SELECT * FROM meters WHERE ts >= NOW - 1h;
SELECT * FROM meters WHERE ts >= NOW - 10m;
SELECT * FROM meters WHERE ts >= NOW - 7d;
```

时间字符串支持 `'YYYY-MM-DD HH:MM:SS[.mmm]'` 与 ISO8601/RFC3339。

Python 侧建议用参数化或显式格式化时间：

```python
start = datetime(2026, 9, 28, 10, 0, 0)
end = start + timedelta(hours=1)
sql = f"SELECT * FROM meters WHERE ts >= '{start:%Y-%m-%d %H:%M:%S}' AND ts < '{end:%Y-%m-%d %H:%M:%S}'"
```

## 按条件取数

```sql
-- 普通列条件
SELECT * FROM meters WHERE voltage > 220;
SELECT * FROM meters WHERE current BETWEEN 10 AND 12;

-- 标签条件（超级表）
SELECT * FROM meters WHERE location = 'Shanghai';
SELECT * FROM meters WHERE groupid IN (2, 3, 4);

-- 逻辑组合
SELECT * FROM meters
WHERE location = 'Beijing'
  AND groupid = 3
  AND voltage > 215
  AND phase IS NOT NULL;

-- 去重
SELECT DISTINCT location FROM meters;
```

伪列 `TBNAME` 表示子表名：

```sql
SELECT TBNAME, ts, current FROM meters WHERE TBNAME = 'd1001';
```

## 排序与取最新 N 条

```sql
-- 最新 5 条（倒序）
SELECT ts, current FROM meters ORDER BY ts DESC LIMIT 5;

-- 最旧 5 条（默认升序 ASC）
SELECT ts, current FROM meters ORDER BY ts ASC LIMIT 5;

-- 多列排序
SELECT * FROM meters ORDER BY ts DESC, voltage DESC LIMIT 10;
```

## 分页

```sql
SELECT * FROM meters ORDER BY ts LIMIT 10 OFFSET 0;   -- 第 1 页
SELECT * FROM meters ORDER BY ts LIMIT 10 OFFSET 10;  -- 第 2 页
-- 等价简写
SELECT * FROM meters LIMIT 10, 20;
```

> 分页务必配合 `ORDER BY`，否则顺序不保证。

## 聚合查询

```sql
SELECT
  COUNT(*)        AS cnt,
  AVG(current)    AS avg_cur,
  MAX(voltage)    AS max_v,
  MIN(phase)      AS min_p,
  SUM(current)    AS sum_cur,
  SPREAD(voltage) AS v_spread      -- 最大最小之差
FROM meters
WHERE ts >= '2026-09-28 10:00:00' AND ts < '2026-09-28 11:00:00';
```

常用聚合：`COUNT / SUM / AVG / MIN / MAX / STDDEV / VARIANCE / PERCENTILE / APERCENTILE / MODE / SPREAD`。

## 分组：GROUP BY / PARTITION BY

```sql
-- 按标签分组聚合
SELECT location, COUNT(*), AVG(current)
FROM meters GROUP BY location;

-- PARTITION BY：每个子表独立计算（分区内聚合）
SELECT TBNAME, COUNT(*), LAST(ts), LAST(current)
FROM meters PARTITION BY TBNAME;
```

区别：
- `GROUP BY`：每组只输出一行聚合，SELECT 列表受限（聚合/分组键/常量）。
- `PARTITION BY`：分片内可做任意标量/聚合/窗口运算，需要“先分组再窗口/每设备聚合”时只能用它。

> **实测注意**：`PARTITION BY ... ORDER BY ... LIMIT n` 中 **LIMIT 是全局语义**
> （对总行数截断，不是每分区 n 条）。每设备最新 1 条用 `LAST_ROW`，
> 每设备最新 N 条需逐子表查询或在应用层处理。

## HAVING 过滤

```sql
-- 聚合后筛选
SELECT location, AVG(current) AS a
FROM meters GROUP BY location
HAVING a > 11;

-- 分片/窗口结果筛选
SELECT location, COUNT(*) FROM meters
PARTITION BY location HAVING COUNT(*) > 50;
```

`WHERE` 在计算前过滤输入，`HAVING` 在分组/窗口计算后过滤结果。

## JOIN

TDengine 3.x 的 INNER/LEFT JOIN **要求连接条件包含主时间戳相等**（实测 3.4.2.8：
仅按标签/普通列相等 JOIN 会报
`Join requires valid time series input and primary timestamp equal condition`）：

```sql
-- 两张时间线按时间戳对齐连接（采集时刻相同的多设备数据拼接）
SELECT a.ts, a.current, b.voltage
FROM d1001 a JOIN d1002 b ON a.ts = b.ts
WHERE a.ts >= '2026-09-28 10:00:00' AND a.ts < '2026-09-28 10:01:00';

-- 时间戳相等 + 附加等值条件（标签/列）
SELECT a.ts, a.current, b.voltage
FROM d1001 a JOIN d1002 b ON a.ts = b.ts AND a.groupid = b.groupid LIMIT 5;
```

> **"超级表 × 维度表"按标签关联不支持**（维度表无对齐时间戳）。
> 正确建模：把维度属性直接做成超级表的 **TAGS**（这正是 TDengine 的设计意图），
> 查询用 `WHERE tag = ...` / `GROUP BY tag` 即可，无需 JOIN。

限制：JOIN 两侧需时间范围过滤；窗口子句（INTERVAL 等）与 JOIN 混用不支持。

## CASE WHEN 与类型转换

```sql
-- 条件映射（状态打标）
SELECT ts, current,
  CASE WHEN voltage >= 220 THEN 'high'
       WHEN voltage >= 210 THEN 'mid'
       ELSE 'low' END AS level
FROM meters WHERE ts >= NOW - 5m;

-- CAST 显式转换
SELECT CAST(current AS INT), CAST(location AS BINARY(16)) FROM meters LIMIT 5;
```

## 常用时间与字符串函数（3.4.x 实测可用）

```sql
SELECT NOW(), TODAY(), TIMEZONE();
SELECT TO_ISO8601(ts) FROM meters LIMIT 1;
-- TO_UNIXTIMESTAMP 只接受字符串字面量，不能直接传 ts 列（实测报 Invalid parameter data type）
SELECT TO_UNIXTIMESTAMP('2026-09-28 10:00:00');
SELECT TIMEDIFF('2026-09-28 10:00:05', '2026-09-28 10:00:00');  -- 5s
SELECT TIMETRUNCATE(ts, 1m) FROM meters LIMIT 1;   -- 截断到分钟
SELECT WEEK(ts), DAYOFWEEK(ts) FROM meters LIMIT 1;
```

> 实测 3.4.2.8 **不存在** `DAY / DAYOFMONTH / DAYOFYEAR / HOUR / MINUTE` 函数
> （报 `function ... is not defined`），取小时/分钟请用 `TIMETRUNCATE` 或在
> Python 侧解析时间戳。

字符串函数（标签/varchar 列常用）：

```sql
SELECT CONCAT(location, '-厂区') FROM meters LIMIT 3;
SELECT CONCAT_WS('-', location, CAST(groupid AS VARCHAR)) FROM meters LIMIT 3;
SELECT LENGTH(location), UPPER(location), LOWER(location) FROM meters LIMIT 3;
SELECT SUBSTRING(location, 1, 3) FROM meters LIMIT 3;
```

## 子查询

```sql
-- 先聚合再过滤
SELECT loc, a FROM (
  SELECT location AS loc, AVG(current) AS a
  FROM meters GROUP BY location
) WHERE a > 11;

-- 子查询 + 外层取数
SELECT * FROM (
  SELECT ts, current, DIFF(current) AS dc FROM d1001
) WHERE dc IS NOT NULL;
```

## JSON 标签查询（3.4.x 实测）

超级表用 JSON 标签（见 write.md）后，取值/过滤语法：

```sql
-- 取键值：meta->'key'；SELECT 列表中返回带 JSON 引号的字符串 '"L1"'
SELECT DISTINCT TBNAME, meta->'line' FROM dev;

-- WHERE 过滤：比较值用裸值（不带内层引号）
SELECT LAST(v) FROM dev WHERE meta->'line' = 'L1';

-- 键不存在 → 返回 NULL（可用 IS NULL 筛查缺键设备）
SELECT TBNAME FROM dev WHERE meta->'fw' IS NULL;
```

**语义对照（实测，taosws 0.7.0 + 3.4.2.8）：**

| 用法 | 示例 | 结果 |
| --- | --- | --- |
| 显示取值 | `SELECT meta->'line'` | `'"L1"'`（带引号字符串） |
| 等值过滤 | `WHERE meta->'line' = 'L1'` | ✅ 命中 |
| 等值过滤（带引号） | `WHERE meta->'line' = '"L1"'` | ❌ 不命中 |
| 缺键 | `meta->'fw'` | `NULL` |
| `->>` / `JSON_EXTRACT` / `JSON_KEYS` | — | ❌ 本版本不支持 |

> 处理显示值时记得 `strip('"')` 或 `json.loads` 去引号。

## 返回类型说明（taosws 实测）

- 经 `conn.query()` 迭代（含封装 `query_tuples/query_dicts/query_df`）：
  **TIMESTAMP 列返回字符串**，如 `'2026-09-28 10:00:00 +08:00'`；
  pandas 分析时可 `df['ts'] = pd.to_datetime(df['ts'])` 转回时间类型。
- 经 `conn.cursor()` 游标（fetchall 等）：TIMESTAMP 返回
  `datetime.datetime`（带 tzinfo）；但 cursor 路径**不继承 USE 的当前库**，
  表名需带库前缀或连接时指定 database。

## 注意事项

1. 查询尽量**带时间范围**，避免全表扫描；时序库按时间裁剪最有效。
2. 标签过滤走标签索引；普通列过滤会扫描数据。
3. `TaosResult` 一次性消费，需要复用先 `list()`。
4. 分页/取最新务必 `ORDER BY`。
5. 聚合不能与不兼容的选择函数混用（如 `LAST_ROW` 与窗口/部分聚合），报错时调整 SELECT 组合或拆成子查询。
6. 大结果集用游标 `fetchmany` 分批拉取，或在 SQL 中 `LIMIT`。
