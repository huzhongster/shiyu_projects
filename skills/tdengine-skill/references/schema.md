# 数据建模（库 / 超级表 / 子表 / 标签）

## 目录
- [核心概念](#核心概念)
- [创建数据库](#创建数据库)
- [创建超级表](#创建超级表)
- [子表与自动建表](#子表与自动建表)
- [数据类型与映射](#数据类型与映射)
- [时间精度与时区](#时间精度与时区)
- [常用 DDL](#常用-ddl)
- [建模最佳实践](#建模最佳实践)

## 核心概念

- **数据库 DATABASE**：包含若干超级表/普通表，决定数据保留时长、时间精度等。
- **超级表 STABLE**：同一类型设备的“模板”，定义**普通列**（采集量，随时间变化）和**标签列 TAGS**（设备静态属性）。
- **子表 SUBTABLE**：一张子表对应**一个具体采集点/设备**，继承超级表结构与一组固定标签。
- **标签 TAGS**：设备的静态/缓变属性（如设备型号、位置、分组），用于过滤与分组，不随每条数据重复存储。
- **首列必须为 TIMESTAMP**：作为主键。

典型关系：`meters（超级表）` 下辖 `d1001 / d1002 / ...` 多张子表，每张子表是一块电表。

## 创建数据库

```sql
CREATE DATABASE IF NOT EXISTS power
  KEEP 365          -- 数据保留天数（可写多个值，如 KEEP 365,30,30）
  DURATION 10       -- 数据文件时间跨度（天）
  BUFFER 16         -- 写内存池大小（MB 相关）
  PRECISION 'ms';   -- 时间戳精度：ms(默认) / us / ns
```

常用参数：

| 参数 | 含义 | 常见值 |
| --- | --- | --- |
| `KEEP` | 数据保留天数 | `365`、`3650` |
| `DURATION` | 单个数据文件覆盖天数 | `10` |
| `BUFFER` | 写入内存池大小 | `16`、`256` |
| `VGROUPS` | vgroup 数量（高并发写入可调大） | `4`、`8` |
| `PRECISION` | 时间精度 `ms/us/ns` | `ms` |
| `REPLICA` | 副本数（集群） | `1`、`3` |
| `WAL_RETENTION_PERIOD` | WAL 保留秒数；**数据订阅（TMQ）前提**，默认 0 不保留 | `3600` |

> ⚠️ **vnode 配额（单机实测 3.4.2.8）**：每个 dnode 的 vgroup 总数有上限
> （随内存计算，本机 13）。建库报 `0x03BA Vnodes exhausted` 或
> `Failed to create vgroup` 时，用 `SHOW VGROUPS` 检查占用，DROP
> 不用的库释放；测试/演示库建议 `VGROUPS 1`（默认 2 会浪费配额）。

## 创建超级表

```sql
CREATE STABLE IF NOT EXISTS meters (
    ts      TIMESTAMP,   -- 主键，首列
    current FLOAT,       -- 电流
    voltage INT,         -- 电压
    phase   FLOAT        -- 相位
) TAGS (
    groupid  INT,            -- 标签：分组
    location BINARY(64)      -- 标签：位置
);
```

要点：
- `BINARY(n)` 定长字节串，`n` 为最大字节数（中文按 UTF-8 占 3 字节，长度要留够）；
- 标签可以是任意支持的类型，数量与长度在建表时确定；
- 普通列最多可达数千列，标签列最多 128 个；
- **JSON 只能做标签不能做普通列**；不同设备元数据不固定时用它建模，
  避免为每种型号建表（写入/查询语法见 write.md / query.md 的 JSON 小节）：

```sql
CREATE STABLE dev(ts TIMESTAMP, v FLOAT) TAGS(meta JSON);
INSERT INTO dev_l1 USING dev TAGS('{"line":"L1","area":"A"}') VALUES (NOW, 1.1);
```

## 子表与自动建表

无需提前手动建子表，写入时用 `子表 USING 超级表 TAGS(...)` 自动创建：

```sql
-- 若 d1001 不存在，则按标签 (2,'Shanghai') 自动建表
INSERT INTO d1001 USING meters TAGS(2, 'Shanghai')
VALUES ('2026-09-28 10:00:00.000', 10.3, 219, 0.31);
```

显式建子表（少用）：

```sql
CREATE TABLE d1002 USING meters TAGS(3, 'Beijing');
```

## 数据类型与映射

| TDengine 类型 | Python 类型 | 说明 |
| --- | --- | --- |
| `TIMESTAMP` | `datetime.datetime` | 纳秒精度时返回整数（Python 纳秒支持不完善） |
| `TINYINT` / `SMALLINT` / `INT` / `BIGINT` | `int` | 1/2/4/8 字节整型 |
| `FLOAT` / `DOUBLE` | `float` | 单/双精度浮点 |
| `BOOL` | `bool` | 布尔 |
| `BINARY` / `NCHAR` | `str` | 字节串 / 多字节字符 |
| `DECIMAL` | `decimal.Decimal` | 定点小数 |
| `JSON` | `str` | JSON（标签） |
| `VARBINARY` / `BLOB` / `GEOMETRY` | `bytearray` | 二进制 / 几何 |

> 无符号整型：`TINYINT UNSIGNED` 等，Python 端仍映射为 `int`。

## 时间精度与时区

- 时间精度在建库时由 `PRECISION` 决定（默认毫秒）。
- 通过 STMT2 写入时，用 `millis_/micros_/nanos_timestamps_to_column` 明确告知单位，连接器会自动换算到库精度。
- 时间单位缩写（用于时间运算、窗口）：

| 单位 | 含义 | 单位 | 含义 |
| --- | --- | --- | --- |
| `b` | 纳秒 | `h` | 小时 |
| `u` | 微秒 | `d` | 天 |
| `a` | 毫秒（默认） | `w` | 周（7 天） |
| `s` | 秒 | `n` | 月（自然单位） |
| `m` | 分钟 | `y` | 年 |

时区：
- 连接参数 `timezone="Asia/Shanghai"` 可固定会话时区；
- 避免“差 8 小时”：客户端、服务端、数据库时区保持一致，或统一使用 UTC 传输。

## 常用 DDL

```sql
-- 查看
SHOW DATABASES;
USE power;
SHOW STABLES;
DESCRIBE meters;                 -- 查看列与标签
SELECT TBNAME FROM meters;       -- 查看超级表下子表名

-- 修改标签（增加/删除/改长度）
ALTER STABLE meters ADD TAG new_tag INT;
ALTER STABLE meters DROP TAG new_tag;
ALTER STABLE meters MODIFY TAG location BINARY(128);

-- 修改普通列
ALTER STABLE meters ADD COLUMN temp FLOAT;
ALTER STABLE meters DROP COLUMN temp;

-- 删除
DROP TABLE IF EXISTS d1001;
DROP DATABASE IF EXISTS power;
```

查询子表标签（推荐用系统表）：

```sql
SELECT table_name, tag_name, tag_type, tag_value
FROM information_schema.ins_tags
WHERE stable_name = 'meters';
```

## 建模最佳实践

1. **一个采集点一张子表**：切勿把多个设备的数据混写到同一张子表。
2. **标签放静态/分类属性**（位置、型号、分组），采集量放普通列；不要把高频变化的值放标签。
3. **BINARY 长度留足**：中文按 3 字节估算，避免截断。
4. **首列时间戳、写入尽量按时间递增**：乱序/补数据虽支持，但顺序写入性能最好。
5. **高并发写入**：适当调大 `VGROUPS` / `BUFFER`，并使用批量参数绑定。
6. **按查询周期规划 KEEP / 降采样**：原始数据保留期 + 聚合数据长期保留。
