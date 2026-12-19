# 写入数据（存数）

## 目录
- [方式选型](#方式选型)
- [SQL 写入](#sql-写入)
- [STMT2 参数绑定（推荐）](#stmt2-参数绑定推荐)
- [类型辅助函数速查](#类型辅助函数速查)
- [多子表批量写入](#多子表批量写入)
- [旧版 STMT（了解）](#旧版-stmt了解)
- [Schemaless 无模式写入](#schemaless-无模式写入)
- [Schemaless 多协议（OpenTSDB）](#schemaless-多协议opentsdb)
- [JSON 标签写入](#json-标签写入)
- [req_id 链路追踪](#req_id-链路追踪)
- [封装的自动类型推断](#封装的自动类型推断)
- [最佳实践与注意事项](#最佳实践与注意事项)

## 方式选型

| 方式 | 接口 | 适用 | 说明 |
| --- | --- | --- | --- |
| **STMT2 参数绑定** | `conn.stmt2_statement()` | 批量、高频、生产 | 预编译、不拼接 SQL，防注入、性能最高（推荐） |
| SQL INSERT | `conn.execute()` | 低频、脚本、DDL | 直观，注意字符串/时间转义 |
| Schemaless | `conn.schemaless_insert()` | 行协议接入、迁移 | 无需预建表，支持 InfluxDB/OpenTSDB/JSON |

> 要求：taos-ws-py **0.5.1+**、TDengine **v3.3.5.0+** 使用 STMT2。

## SQL 写入

```python
conn.execute("USE power")

# 自动建子表 + 一次多行
conn.execute("""
INSERT INTO d1001 USING meters TAGS(2, 'Shanghai') VALUES
  ('2026-09-28 10:00:00.000', 10.3, 219, 0.31),
  ('2026-09-28 10:00:01.000', 12.6, 218, 0.33)
""")

# 一次写入多张子表
conn.execute("""
INSERT INTO d1001 USING meters TAGS(2,'Shanghai') VALUES ('2026-09-28 10:00:00', 10.3, 219, 0.31)
        d1002 USING meters TAGS(3,'Beijing')  VALUES ('2026-09-28 10:00:00', 11.2, 220, 0.28)
""")

# 使用 NOW 写入当前时刻；NOW+1a 表示当前 +1 毫秒
conn.execute("INSERT INTO d1001 VALUES (NOW, 11.0, 220, 0.30)")
```

`execute()` 返回受影响行数。

## STMT2 参数绑定（推荐）

完整流程：`stmt2_statement()` → `prepare(sql)` →（构造每表的绑定视图）→ `bind([...])` → `execute()` → `close()`。

```python
import time
import taosws

conn = taosws.connect(user="root", password="taosdata", host="127.0.0.1", port=6041)
conn.execute("USE power")

stmt2 = conn.stmt2_statement()
stmt2.prepare("INSERT INTO ? USING meters TAGS(?,?) VALUES (?,?,?,?)")

# 毫秒时间戳
ts = [int(time.time() * 1000) + i for i in range(3)]

view = taosws.stmt2_bind_param_view(
    table_name="d1002",
    tags=[
        taosws.int_to_tag(3),
        taosws.varchar_to_tag("Beijing"),
    ],
    columns=[
        taosws.millis_timestamps_to_column(ts),
        taosws.floats_to_column([11.2, 11.5, 11.7]),
        taosws.ints_to_column([220, 222, 221]),
        taosws.floats_to_column([0.28, 0.29, 0.30]),
    ],
)
stmt2.bind([view])
affected = stmt2.execute()
print("写入：", affected)

stmt2.close()
conn.close()
```

推荐的 SQL 形式：

```sql
-- 子表不存在：指定标签自动建表（多表一次 bind，首选）
INSERT INTO ? USING meters TAGS(?,?) VALUES (?,?,?,?)
-- 或显式列出标签列：
INSERT INTO ? USING meters (groupid, location) TAGS(?,?) VALUES (?,?,?,?)
```

> **实测坑（taos-ws-py 0.7.0）**：子表已存在、不带标签的写入**不能用**
> `INSERT INTO ? VALUES(...)` 表名占位形式（bind 时报 `fields is empty`）。
> 正确做法是把子表名写死在 SQL 里，且 `stmt2_bind_param_view` 的
> `table_name` 传空串：
>
> ```python
> stmt2.prepare("INSERT INTO d9000 VALUES (?,?,?,?)")   # 表名写死
> view = taosws.stmt2_bind_param_view(table_name="", tags=[], columns=[...])
> ```
>
> 封装 `insert_rows/insert_many` 传空 `tags` 时已自动按此处理。

## 类型辅助函数速查

所有函数均接收一个 **list**，元素为对应 Python 值，`None` 表示 NULL。

**标签（`*_to_tag`）**

| 类型 | 函数 |
| --- | --- |
| 整型 | `tiny_int_to_tag` `small_int_to_tag` `int_to_tag` `big_int_to_tag` |
| 无符号整型 | `u_tiny_int_to_tag` `u_small_int_to_tag` `u_int_to_tag` `u_big_int_to_tag` |
| 浮点 | `float_to_tag` `double_to_tag` |
| 布尔 | `bool_to_tag` |
| 字符 | `varchar_to_tag` `nchar_to_tag` |
| 其他 | `timestamp_to_tag` `json_to_tag` `varbinary_to_tag` `geometry_to_tag` |

**普通列（`*_to_column`）**

| 类型 | 函数 |
| --- | --- |
| 整型 | `tiny_ints_to_column` `small_ints_to_column` `ints_to_column` `big_ints_to_column` |
| 无符号整型 | `unsigned_tiny_ints_to_column` `unsigned_small_ints_to_column` `unsigned_ints_to_column` `unsigned_big_ints_to_column` |
| 浮点 | `floats_to_column` `doubles_to_column` |
| 布尔 | `bools_to_column` |
| 字符 | `varchar_to_column` `nchar_to_column` `binary_to_column` |
| 时间戳 | `millis_timestamps_to_column` `micros_timestamps_to_column` `nanos_timestamps_to_column` |
| 定点/JSON/二进制 | `decimal_to_column` `decimal64_to_column` `json_to_column` `varbinary_to_column` `blob_to_column` `geometry_to_column` |

> 时间戳列**只有** millis / micros / nanos 三种整数形式，没有直接接收 `datetime` 的列函数。请先把 `datetime` 转为毫秒：`int(dt.timestamp()*1000)`（封装已自动处理）。

## 多子表批量写入

`bind()` 一次可接收多张表的绑定视图，显著减少往返：

```python
bind_params = []
for i in range(1, 11):                 # 10 个设备
    ts = [base_ms + j for j in range(10)]
    bind_params.append(taosws.stmt2_bind_param_view(
        table_name=f"d_bind_{i}",
        tags=[taosws.int_to_tag(i), taosws.varchar_to_tag(f"loc_{i}")],
        columns=[
            taosws.millis_timestamps_to_column(ts),
            taosws.floats_to_column(currents),
            taosws.ints_to_column(voltages),
            taosws.floats_to_column(phases),
        ],
    ))
stmt2.bind(bind_params)
stmt2.execute()
```

## 旧版 STMT（了解）

TDengine v3.3.5.0 起旧版 STMT 停止维护，新代码用 STMT2。接口形态：

```python
stmt = conn.statement()
stmt.prepare("INSERT INTO ? USING meters TAGS(?,?) VALUES (?,?,?,?)")
stmt.set_tbname_tags("d1", [taosws.int_to_tag(1), taosws.varchar_to_tag("A")])
stmt.bind_param([
    taosws.millis_timestamps_to_column(ts),
    taosws.floats_to_column(currents),
    taosws.ints_to_column(voltages),
    taosws.floats_to_column(phases),
])
stmt.add_batch()
stmt.execute()
stmt.close()
```

## Schemaless 无模式写入

```python
# InfluxDB 行协议：measurement,tag=v field=v timestamp
conn.schemaless_insert(
    ["meters,location=Shanghai,groupid=2 current=10.3,voltage=219 1727490000000000000"],
    taosws.PySchemalessProtocol.Line,
    taosws.PySchemalessPrecision.Nanosecond,
    0,  # ttl
    0,  # req_id
)
```

协议枚举：`PySchemalessProtocol.Line / Telnet / Json`；
精度枚举：`PySchemalessPrecision.Hour/Minute/Second/Millisecond/Microsecond/Nanosecond`。

> **实测坑**：行协议的字符串标签/字段按 **NCHAR** 处理。若复用已存在的
> BINARY/VARCHAR 标签超级表，会报
> `SML:0x334 smlGenerateSchemaAction point type and db type mismatch`。
> 解法：schemaless 使用独立的 measurement 名（自动建 NCHAR 表），或建表时
> 标签直接用 NCHAR 类型。

### Schemaless 多协议（OpenTSDB）

除 InfluxDB 行协议外，schemaless 还支持 OpenTSDB 的 **JSON** 与 **Telnet** 两种格式，适合监控数据迁移：

```python
import json, time
ms = int(time.time() * 1000)

# JSON 格式：metric + timestamp + value + tags
json_line = json.dumps({
    "metric": "opentsdb.current",
    "timestamp": ms,
    "value": 10.3,
    "tags": {"location": "Shenzhen", "groupid": 7},
})
conn.schemaless_insert(
    [json_line],
    taosws.PySchemalessProtocol.Json,        # 协议选 Json
    taosws.PySchemalessPrecision.Millisecond,
    0, 0,
)

# Telnet 格式：metric timestamp value tag=value ...
telnet_line = f"opentsdb.voltage {ms} 219 location=Shenzhen group=7"
conn.schemaless_insert(
    [telnet_line],
    taosws.PySchemalessProtocol.Telnet,      # 协议选 Telnet
    taosws.PySchemalessPrecision.Millisecond,
    0, 0,
)
```

> **表名派生规则**：metric 名中的 `.` 会转为 `_`（如 `opentsdb.current` →
> 子表 `opentsdb_current`，归入同名超级表）。

封装写法（协议名自动映射）：

```python
c.schemaless_lines([json_line], precision="ms", protocol="json")
c.schemaless_lines([telnet_line], precision="ms", protocol="telnet")
```

### JSON 标签写入

设备静态属性不固定（不同型号带不同元数据）时，用 JSON 类型标签建模，
免为每种型号单独建表：

```sql
-- 建表：JSON 只能做标签，不能做普通列
CREATE STABLE dev(ts TIMESTAMP, v FLOAT) TAGS(meta JSON);

-- 写入：标签值直接用 SQL 字面量字符串
INSERT INTO dev_l1 USING dev TAGS('{"line":"L1","area":"A"}')
  VALUES (NOW, 1.1);
```

```python
# 按标签键过滤（注意用裸值，不带内层引号）
rows = conn.query("SELECT LAST(v) FROM dev WHERE meta->'line' = 'L1'").fetchall()
```

> **实测坑（taos-ws-py 0.7.0）**：STMT2 的 `json_to_tag()` 存在双重编码
> bug（Rust 侧把已序列化字符串又包了一层引号），服务端报
> `json error invalide value`。**0.7.0 下 JSON 标签只能用 SQL 字面量写入**，
> 待后续版本修复后再用参数绑定。

### req_id 链路追踪

每条 SQL 可携带请求号，便于在服务端日志 / 排障时关联问题请求：

```python
conn.execute_with_req_id("INSERT INTO d1001 VALUES (NOW, 12.0, 219, 0.32)", 20260928)
result = conn.query_with_req_id("SELECT COUNT(*) FROM meters", 20260929)
```

> 实测可用；普通 `execute/query` 内部会生成默认 req_id，仅在需要
> 业务级追踪时显式指定。

## 封装的自动类型推断

```python
from td_client import TdClient
from datetime import datetime

with TdClient(database="power") as c:
    # 单子表：自动建表，Python 类型自动映射
    c.insert_rows(
        "meters", "d1001",
        [2, "Shanghai"],                  # 标签值
        [
            (datetime(2026, 9, 28, 10, 0, 0), 10.3, 219, 0.31),
            (datetime(2026, 9, 28, 10, 0, 1), 10.5, 220, 0.32),
        ],
    )

    # 多子表
    c.insert_many("meters", [
        {"table": "d1", "tags": [1, "A"], "rows": rows_a},
        {"table": "2", "tags": [2, "B"], "rows": rows_b},
    ])
```

类型推断规则（按列扫描非空值）：含字符串→`varchar`；含 bool→`bool`；含 float→`float`；全 int→`int`；时间戳 `datetime`→毫秒。

## 最佳实践与注意事项

1. **不要手工拼接 INSERT SQL**：时间/浮点/引号易出错且有注入风险，优先 STMT2。
2. **批量写入**：攒批（如每表数百~数千行、或多表一次 `bind`），避免逐行提交。
3. **时间戳**：优先毫秒整数；保证同子表内时间戳唯一且递增（重复时间戳会覆盖旧值）。
4. **NULL**：列函数列表中的 `None` 写为 NULL；标签自动建表时不能为 NULL。
5. **写入幂等**：相同子表+时间戳再次写入会覆盖，失败重试相对安全。
6. **持续上报**：按设备定时采集→攒批→STMT2 写入；批间检测连接，失败重连重试。
7. **吞吐优化**：调大库 `VGROUPS/BUFFER`，多客户端并行，使用多子表批量绑定。
