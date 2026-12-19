# 连接 TDengine（taosws / WebSocket）

## 目录
- [安装依赖](#安装依赖)
- [两种连接方式对比](#两种连接方式对比)
- [快速连接](#快速连接)
- [connect 参数与 DSN](#connect-参数与-dsn)
- [原生连接（可选）](#原生连接可选)
- [SQLAlchemy / pandas 集成](#sqlalchemy--pandas-集成)
- [断线重连](#断线重连)
- [连接排错](#连接排错)
- [常见错误码速查（3.4.x 实测）](#常见错误码速查34x-实测)

## 安装依赖

```bash
# WebSocket 连接（推荐）：包名 taos-ws-py，导入名 taosws
pip install taos-ws-py

# 数据分析可选
pip install pandas
```

> 注意区分：`pip install taos-ws-py`（导入 `taosws`）。WebSocket 方式**不需要**在机器上安装 TDengine 客户端，只需要能访问 taosAdapter 的 **6041** 端口，是 Docker / 远程服务器的首选。

## 两种连接方式对比

| 方式 | 包 / 模块 | 端口 | 是否需本地客户端 | 适用场景 |
| --- | --- | --- | --- | --- |
| **WebSocket（推荐）** | `taos-ws-py` / `taosws` | **6041** | 否 | Docker、容器、远程服务器、跨平台、IO 密集高并发 |
| 原生 Native | `taospy` / `taos` | 6030 | 是（libtaos.so / taos.dll） | 与 TDengine 同机部署、追求极致原生性能 |

WebSocket 性能建议：IO 操作会释放 Python GIL，且数据解析由 Rust/Go 侧完成，在多线程、批量写入场景通常优于受 GIL 制约的原生连接。

## 快速连接

### 关键字参数（最直观）

```python
import taosws

conn = taosws.connect(
    user="root",
    password="taosdata",
    host="127.0.0.1",
    port=6041,
    # database="power",      # 也可连接时直接指定库
    # timezone="Asia/Shanghai",
)
print(conn.query("SELECT SERVER_VERSION()").fields)
conn.close()
```

### DSN 字符串

```python
# 最简：默认 ws://localhost:6041
conn = taosws.connect("ws://root:taosdata@127.0.0.1:6041/power")

# 带参数
conn = taosws.connect(
    "ws://root:taosdata@h1:6041,h2:6041/power"
    "?timezone=Asia/Shanghai&conn_retries=5&read_timeout=300"
)
```

### 使用封装（推荐）

```python
from td_client import TdClient, TdConfig

# 上下文管理，自动连接与关闭
with TdClient(host="127.0.0.1", database="power") as c:
    print(c.query_tuples("SELECT SERVER_VERSION()"))

# 从环境变量读取：TD_HOST / TD_PORT / TD_USER / TD_PASSWORD / TD_DATABASE / TD_TIMEZONE
with TdClient(TdConfig.from_env()) as c:
    ...
```

## connect 参数与 DSN

`taosws.connect()` 既接受 DSN 字符串，也接受关键字参数。

| 参数 | 含义 | 默认 |
| --- | --- | --- |
| `user` | 用户名 | `root` |
| `password` | 密码 | `taosdata` |
| `host` | 主机地址 | `localhost` |
| `port` | 端口 | `6041` |
| `database` | 连接后默认库 | 无 |
| `timezone` | IANA 时区，如 `Asia/Shanghai` | 本地时区 |
| `conn_retries` | 连接失败最大重试次数 | `5` |
| `retry_backoff_ms` | 重试初始等待（毫秒），指数增长 | `200` |
| `retry_backoff_max_ms` | 重试最大等待（毫秒） | `2000` |
| `read_timeout` | 响应超时（秒，不含订阅） | `300` |
| `compression` | 是否启用压缩 | `false` |

DSN URL 规范：

```text
[ws|wss]://[user:password@]host1:port1[,host2:port2][/database][?k=v&...]
```

- 多地址用英文逗号分隔，用于负载均衡/故障转移；
- IPv6 地址必须用中括号：`[::1]`、`[2001:db8::1]`；
- `wss://` 表示启用 TLS；
- 云服务可用 `token` 参数鉴权。

## 原生连接（可选）

仅在已安装 TDengine 客户端驱动时可用：

```bash
pip install taospy
```

```python
import taos

conn = taos.connect(
    host="127.0.0.1",
    port=6030,
    user="root",
    password="taosdata",
    database="power",
)
cursor = conn.cursor()
cursor.execute("SELECT SERVER_VERSION()")
print(cursor.fetchall())
cursor.close()
conn.close()
```

若报找不到 `taos` / `libtaos`，说明本机未装客户端驱动——请直接改用 WebSocket 方式。

## SQLAlchemy / pandas 集成

taosws 自带 SQLAlchemy 方言，可直接用 `create_engine` + `pd.read_sql` 做数据分析：

```bash
pip install sqlalchemy pandas
```

```python
import pandas as pd
from sqlalchemy import create_engine

engine = create_engine(
    "taosws://root:taosdata@127.0.0.1:6041/power?timezone=Asia/Shanghai"
)
df = pd.read_sql(
    "SELECT ts, current, voltage FROM meters WHERE ts > NOW - 10m",
    engine,
)
print(df.dtypes)
```

> **实测（taosws 0.7.0）**：
> - DSN scheme 为 `taosws://`（不是 `ws://`），路径段即库名；
> - 返回的 TIMESTAMP 列是 **UTC tz-aware datetime**
>   （本地 10:00 → `2026-09-28 02:00:00+00:00`），与原生 `conn.query()`
>   返回的本地时间字符串不同——展示前需 `df['ts'].dt.tz_convert('Asia/Shanghai')`；
> - 首次使用会有 SAWarning（statement cache 提示），无害；
> - 分析场景建议 SQLAlchemy，业务读写建议封装 `TdClient`（性能更可控）。

## 断线重连

封装 `TdClient` 已内置：
- 建立连接时按 `conn_retries` + 外层退避重试；
- 捕获到连接失效后可调用 `reconnect()` 重建。

```python
c = TdClient(host="127.0.0.1")
c.connect()
try:
    c.execute("INSERT INTO d VALUES (NOW, 1)")
except ConnectionError:
    c.reconnect()
    c.execute("INSERT INTO d VALUES (NOW, 1)")
finally:
    c.close()
```

> 生产中建议：批量写入任务在每批之间检测连接；失败时重连并重试当前批次（注意 TDengine 写入幂等：相同子表 + 相同时间戳会覆盖，重试相对安全）。

## 连接排错

| 现象 | 可能原因 | 处理 |
| --- | --- | --- |
| `connection refused` / 连不上 | 6041 未映射、服务未启动、防火墙拦截 | Docker 加 `-p 6041:6041`；检查 `taosadapter` 进程；放行防火墙 |
| WebSocket 握手/认证失败 | 用户密码错误、库不存在 | 核对 `user/password`；`database` 需已创建 |
| `taosAdapter` 相关错误 | taosAdapter 未启动 | 新版官方镜像默认开启；老版本需单独启动 taosadapter |
| 时间差 8 小时 | 客户端/服务端时区不一致 | 连接指定 `timezone="Asia/Shanghai"`，或统一传 UTC |
| 原生方式 `Library not loaded` | 未装 TDengine 客户端 | 改用 WebSocket，或安装匹配版本客户端 |
| 连上但查询超时 | 结果集过大 / 网络慢 | 调大 `read_timeout`；查询加时间范围与 `LIMIT` |

验证端口连通（本机）：

```bash
# PowerShell
Test-NetConnection -ComputerName 127.0.0.1 -Port 6041
```

## 常见错误码速查（3.4.x 实测）

以下错误码均在 TDengine 3.4.2.8 + taosws 0.7.0 实测复现，附常见诱因与处理：

| 错误码 / 报错 | 含义 | 常见诱因与处理 |
| --- | --- | --- |
| `0xE001` / 连接被拒 | WebSocket 连不上 | 6041 未映射 / taosadapter 未启动 / 防火墙；用封装 `reconnect()` 自动退避重试 |
| `0x0388` Database not exist | 连接时指定库不存在 | `connect(database=...)` 的库未创建；先 `CREATE DATABASE` 或去掉该参数 |
| `0x2616` Database not specified | 未指定当前库 | 游标 `conn.cursor()` 路径**不继承** `USE`：改用封装 `query_*/execute`（走 `conn.query`）或 SQL 里显式带库名前缀 |
| `0x2641` | 建表约束失败 | 任何表（含维度普通表）首列必须 TIMESTAMP，否则建表被拒 |
| `0x0216` syntax error (table_name is expected) | SQL 语法错 | 高频陷阱：`meta` 等保留关键字作表名（CREATE 能过、INSERT 报错）；多行 VALUES 里重复 `NOW` 也可能触发，建议用 `NOW+0a / NOW+1a` 错开 |
| `SML:0x334` | schemaless 标签类型冲突 | 行协议字符串标签写入 BINARY 标签列：把超级表标签改为 NCHAR，或专用 measurement 自动建表 |
| `fields is empty` | STMT2 绑定缺字段 | 无标签批量参数绑定不能用 `INSERT INTO ? VALUES(...)` 占位表名：SQL 里写死表名且 bind 视图 `table_name=""`（详见 write.md） |
| `0x2664` Not supported join | JOIN 条件缺时间戳相等 | 3.x JOIN 必须含主时间戳相等条件；维度属性应建模为 TAGS 而非 JOIN |
| `0x0374` function … is not defined | 函数不存在 | 3.4.2.8 无 `DAY/DAYOFMONTH/HOUR/MINUTE/TO_JSON`；用 `WEEK/DAYOFWEEK/TIMETRUNCATE` 替代 |
| `0x2802` Invalid parameter data type | 函数入参类型错 | 如 `TO_UNIXTIMESTAMP(ts 列)`——只接受字符串字面量 |
| `0x2600` syntax error near … | 语法不支持 | 如 `TO_JSON(row)` 在 3.4.x 不支持；对照官方文档确认版本特性 |
| `0x03BA` Vnodes exhausted | dnode 的 vgroup 配额用尽 | 单机 dnode vgroup 总数有上限（随内存，本机 13）；`SHOW VGROUPS` 检查，DROP 闲置库释放；新建测试/演示库用 `VGROUPS 1` |
| `0x03EB` Topic subscribed cannot be dropped | 删主题时仍有活跃/残留订阅 | 消费端 close 后服务端保留订阅状态数秒；等 1~3s 重试 `DROP TOPIC`（封装脚本已带重试） |
| Consumer 报 `Could not open library: libtaos.so` | 订阅者未显式走 WebSocket，退回原生库 | `taosws.Consumer` 必须配 `td.connect.websocket.scheme=ws` + `td.connect.ip/port/user/pass`；或用 `TdClient.consumer()` 自动注入 |
