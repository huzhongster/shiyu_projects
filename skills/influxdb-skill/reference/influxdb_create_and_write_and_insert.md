太棒的问题！创建 Bucket 和写入数据是 InfluxDB 2.x 的核心操作。以下提供 **完整、生产级、带错误处理** 的 Python 实战代码，覆盖所有关键场景：

---

## 🔑 前置：必备初始化（所有操作基础）

```python
from influxdb_client import InfluxDBClient, BucketRetentionRules, Point, WritePrecision
from influxdb_client.client.exceptions import InfluxDBError
import time

# 配置（务必替换为你的实际值）
url = "http://localhost:8086"
token = "your-super-secret-token"  # 需具备 buckets:write 和 orgs:read 权限
org = "your-org-name"              # 组织名称（非ID）
org_id = "your-org-id"             # 重要！创建 Bucket 需要 org_id（见下文获取方式）

# 创建客户端
client = InfluxDBClient(url=url, token=token, org=org)
```

> 💡 **如何获取 org_id？**
> ```python
> # 方法1：通过组织名称查询（推荐）
> org_api = client.organizations_api()
> orgs = org_api.find_organizations()
> target_org = next((o for o in orgs if o.name == org), None)
> if target_org:
>     org_id = target_org.id
>     print(f"Found org_id: {org_id}")
> 
> # 方法2：从 InfluxDB UI 查看：Account → Organizations → 点击组织 → URL 中的 ID
> ```

---

## 🗑️ 一、创建 Bucket（含保留策略）

### ✅ 方式1：标准创建（带保留时间）
```python
buckets_api = client.buckets_api()

# 创建保留7天的 Bucket
retention_rules = BucketRetentionRules(type="expire", every_seconds=7 * 86400)  # 7天

try:
    bucket = buckets_api.create_bucket(
        bucket_name="iot_sensor_data",
        retention_rules=retention_rules,
        org_id=org_id  # 必须用 org_id，不是 org 名称！
    )
    print(f"✅ Bucket 创建成功！ID: {bucket.id}, 名称: {bucket.name}")
except InfluxDBError as e:
    if "name is already in use" in str(e):
        print("⚠️ Bucket 已存在，跳过创建")
    else:
        raise
```

### ✅ 方式2：无限保留（监控/日志场景）
```python
bucket = buckets_api.create_bucket(
    bucket_name="permanent_logs",
    org_id=org_id
    # 不传 retention_rules = 永久保留
)
```

### ✅ 方式3：检查是否存在（避免重复创建）
```python
def get_or_create_bucket(bucket_name: str, retention_days: int = 30):
    """安全创建 Bucket：存在则返回，不存在则创建"""
    try:
        # 尝试按名称查找
        existing = buckets_api.find_bucket_by_name(bucket_name)
        if existing:
            print(f"ℹ️ Bucket '{bucket_name}' 已存在 (ID: {existing.id})")
            return existing
    except:
        pass  # 不存在时会抛异常，直接创建
    
    # 创建新 Bucket
    rules = BucketRetentionRules(type="expire", every_seconds=retention_days * 86400)
    new_bucket = buckets_api.create_bucket(
        bucket_name=bucket_name,
        retention_rules=rules,
        org_id=org_id
    )
    print(f"✅ 新建 Bucket: {new_bucket.name} (保留 {retention_days} 天)")
    return new_bucket

# 使用示例
sensor_bucket = get_or_create_bucket("factory_sensors", retention_days=90)
```

---

## ✍️ 二、写入数据（4种主流方式）

### 🔹 方式1：使用 Point 对象（最推荐！类型安全）
```python
write_api = client.write_api(write_options=SYNCHRONOUS)  # 同步写入（简单场景）

# 单条写入
point = Point("temperature") \
    .tag("location", "server_room") \
    .tag("sensor_id", "T-001") \
    .field("value", 23.5) \
    .field("battery", 98.2) \
    .time(time.time_ns(), WritePrecision.NS)  # 纳秒级时间戳

write_api.write(bucket="iot_sensor_data", org=org, record=point)
print("✅ 单条 Point 写入成功")
```

### 🔹 方式2：批量写入（高性能场景）
```python
points = []
for i in range(100):
    p = Point("cpu_usage") \
        .tag("host", f"server-{i%5}") \
        .field("usage_percent", 20.0 + i % 30) \
        .time(time.time_ns() - i * 1_000_000_000)  # 模拟历史时间
    points.append(p)

# 批量写入（自动分批，避免超限）
write_api.write(bucket="iot_sensor_data", org=org, record=points)
print(f"✅ 批量写入 {len(points)} 条数据")
```

### 🔹 方式3：Line Protocol 字符串（兼容旧系统）
```python
line = 'weather,location=us-midwest temperature=82 1465839830100400200'
write_api.write(bucket="iot_sensor_data", org=org, record=line)

# 多行写入
lines = [
    'sensor,device=001 value=25.3 1717020800000000000',
    'sensor,device=002 value=26.1 1717020801000000000'
]
write_api.write(bucket="iot_sensor_data", org=org, record="\n".join(lines))
```

### 🔹 方式4：字典列表（快速原型）
```python
data = [
    {
        "measurement": "humidity",
        "tags": {"room": "kitchen", "floor": "1"},
        "fields": {"value": 65.2, "battery": 92},
        "time": time.time_ns()
    },
    {
        "measurement": "humidity",
        "tags": {"room": "bedroom", "floor": "2"},
        "fields": {"value": 58.7},
        "time": time.time_ns() - 1_000_000_000
    }
]
write_api.write(bucket="iot_sensor_data", org=org, record=data)
```

---

## ⚡ 三、高级写入：异步 + 回调（高吞吐场景）

```python
from influxdb_client.client.write_api import WriteOptions, WriteType
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# 配置异步写入（带重试和回调）
write_api = client.write_api(
    write_options=WriteOptions(
        write_type=WriteType.ASYNCHRONOUS,  # 异步
        batch_size=500,                     # 每500条提交一次
        flush_interval=10_000,              # 10秒强制刷新
        retry_interval=3_000,               # 失败后3秒重试
        max_retries=3,
        max_retry_delay=30_000,
        exponential_base=2
    )
)

# 成功/失败回调
def success_callback(conf, data):
    logger.info(f"✅ 写入成功: {len(data)} 条")

def error_callback(conf, data, exception):
    logger.error(f"❌ 写入失败: {exception}")
    # 可在此处添加告警逻辑

write_api.listen(success_callback, error_callback)

# 持续写入（异步缓冲）
for i in range(10000):
    p = Point("metrics").tag("id", str(i)).field("val", i % 100)
    write_api.write(bucket="iot_sensor_data", org=org, record=p)
    time.sleep(0.001)  # 模拟数据流

# 关键！程序结束前必须关闭
write_api.close()
client.close()
print("CloseOperation: 所有数据已刷新并关闭连接")
```

---

## 🧪 四、完整验证流程（创建 Bucket → 写入 → 查询）

```python
def end_to_end_demo():
    """端到端演示：创建 Bucket → 写入 → 立即查询验证"""
    bucket_name = "demo_validation"
    
    # 1. 创建 Bucket
    bucket = get_or_create_bucket(bucket_name, retention_days=1)
    
    # 2. 写入测试数据
    write_api = client.write_api(write_options=SYNCHRONOUS)
    test_point = Point("health_check") \
        .tag("env", "demo") \
        .field("status", 1) \
        .field("latency_ms", 12.5)
    write_api.write(bucket=bucket_name, org=org, record=test_point)
    print("✅ 测试数据写入完成")
    
    # 3. 立即查询验证（等待1秒确保写入完成）
    time.sleep(1)
    query_api = client.query_api()
    query = f'''
    from(bucket: "{bucket_name}")
      |> range(start: -5m)
      |> filter(fn: (r) => r._measurement == "health_check")
    '''
    result = query_api.query(query, org=org)
    
    if result and len(result[0].records) > 0:
        rec = result[0].records[0]
        print(f"🔍 验证成功！查到数据: time={rec.get_time()}, status={rec.values['status']}, latency={rec.values['latency_ms']}")
    else:
        print("❌ 未查到刚写入的数据（检查时间范围或 Bucket 权限）")
    
    # 4. 清理（可选）
    # buckets_api.delete_bucket(bucket)

# 执行
end_to_end_demo()
```

---

## ⚠️ 重要注意事项

| 项目 | 说明 |
|------|------|
| **Token 权限** | 创建 Bucket 需 `buckets:write` + `orgs:read`；写入需 `buckets:write` |
| **时间精度** | 默认纳秒(`NS`)，IoT 场景可用 `MS`（`WritePrecision.MS`）节省空间 |
| **批量大小** | 单次写入建议 ≤ 5000 点，超大会触发 413 错误 |
| **异步关闭** | 程序退出前**必须**调用 `write_api.close()`，否则数据丢失！ |
| **错误处理** | 捕获 `InfluxDBError`，检查 `response.status` 和 `response.reason` |
| **时区** | 写入时间戳建议用 UTC，查询时再转换为本地时区 |

---
