当然可以！InfluxDB 是一个高性能的时间序列数据库，广泛用于监控、IoT、日志等场景。从 Python 读取 InfluxDB 数据主要使用官方提供的 **influxdb-client** 库（适用于 InfluxDB 2.x）。如果你使用的是 InfluxDB 1.x，则使用 **influxdb** 库。以下分别给出两种版本的示例。

---

## ✅ 推荐：InfluxDB 2.x + influxdb-client（Python）

### 1. 安装依赖

```bash
pip install influxdb-client
```

### 2. 基本连接与查询

```python
from influxdb_client import InfluxDBClient
from influxdb_client.client.write_api import SYNCHRONOUS

# 配置
url = "http://localhost:8086"
token = "your-token"          # 在 InfluxDB 2.x 中必须提供 token
org = "your-org"
bucket = "your-bucket"

client = InfluxDBClient(url=url, token=token, org=org)
query_api = client.query_api()
```

### 3. 查询样例（Flux 语言）

#### 📌 示例 1：读取最近1小时的所有数据（measurement='temperature'）

```python
query = f'''
from(bucket:"{bucket}")
  |> range(start: -1h)
  |> filter(fn: (r) => r._measurement == "temperature")
'''

tables = query_api.query(query, org=org)

for table in tables:
    for record in table.records:
        print(f"time: {record.get_time()}, value: {record.get_value()}, tags: {record.values}")
```

#### 📌 示例 2：按字段和标签过滤

```python
query = f'''
from(bucket:"{bucket}")
  |> range(start: -24h)
  |> filter(fn: (r) => r._measurement == "cpu" and r._field == "usage_user")
  |> filter(fn: (r) => r.host == "server01")
'''

tables = query_api.query(query, org=org)
for record in tables[0].records:
    print(record.values)
```

#### 📌 示例 3：聚合（每5分钟平均值）

```python
query = f'''
from(bucket:"{bucket}")
  |> range(start: -1d)
  |> filter(fn: (r) => r._measurement == "sensor_data" and r._field == "value")
  |> aggregateWindow(every: 5m, fn: mean, createEmpty: false)
'''

tables = query_api.query(query, org=org)
for record in tables[0].records:
    print(f"{record.get_time()}: {record.get_value()}")
```

#### 📌 示例 4：多字段查询（pivot 后变成列）

```python
query = f'''
import "influxdata/influxdb/schema"

from(bucket:"{bucket}")
  |> range(start: -1h)
  |> filter(fn: (r) => r._measurement == "weather")
  |> pivot(rowKey:["_time"], columnKey: ["_field"], valueColumn: "_value")
'''

tables = query_api.query(query, org=org)
for record in tables[0].records:
    print(record.values)  # 包含 temperature, humidity 等字段作为 key
```

---

## ⚠️ 旧版：InfluxDB 1.x + influxdb（Python）

> 注意：InfluxDB 1.x 已停止主流支持，建议迁移到 2.x。

### 1. 安装

```bash
pip install influxdb
```

### 2. 连接与查询（使用 InfluxQL）

```python
from influxdb import InfluxDBClient

client = InfluxDBClient(host='localhost', port=8086, username='user', password='pass', database='mydb')
```

### 3. 查询样例（InfluxQL）

#### 📌 示例 1：基本 SELECT

```python
result = client.query('SELECT * FROM temperature WHERE time > now() - 1h')
points = list(result.get_points())
for point in points:
    print(point)
```

#### 📌 示例 2：带条件和 GROUP BY

```python
query = "SELECT mean(value) FROM cpu_usage WHERE time > now() - 24h GROUP BY time(10m)"
result = client.query(query)
for point in result.get_points():
    print(point)
```

#### 📌 示例 3：写入数据（供参考）

```python
json_body = [
    {
        "measurement": "temperature",
        "tags": {"location": "room1"},
        "fields": {"value": 23.5}
    }
]
client.write_points(json_body)
```

---

## 🔍 小贴士

- **InfluxDB 2.x 使用 Flux 查询语言**，功能强大但学习曲线略陡。
- **InfluxDB 1.x 使用类 SQL 的 InfluxQL**，更简单但功能有限。
- 可在 InfluxDB UI 中编写和测试 Flux 查询，再复制到 Python 中。
- 时间格式：InfluxDB 默认返回 UTC 时间，注意时区转换。

---
？