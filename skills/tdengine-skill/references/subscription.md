# 数据订阅（TMQ）：实时消费 / 回放

## 目录
- [适用场景](#适用场景)
- [核心概念](#核心概念)
- [完整流程（实测可用）](#完整流程实测可用)
- [消费语义与坑（实测）](#消费语义与坑实测)
- [消费者配置项](#消费者配置项)
- [主题管理 API](#主题管理-api)
- [生产建议](#生产建议)

## 适用场景

- **报警/事件实时推送**：设备写入后秒级推给下游（大屏、规则引擎、通知）
- **增量 ETL**：TDengine → 数仓/MySQL 的持续同步，代替轮询
- **多消费者解耦**：同一主题多个消费组独立进度，互不影响

## 核心概念

| 概念 | 说明 |
| --- | --- |
| Topic（主题） | 数据的订阅入口，需先 `CREATE TOPIC`；删库前必须先删主题 |
| VGroup | 分区（类似 Kafka partition），一个库默认 2 个，消费并行度单位 |
| Consumer Group | 同 `group.id` 的消费者分摊分区、共享消费进度 |
| Offset | 每个分区内的消费位点，可提交/回溯 |

主题两种建法：

```sql
-- 1) 查询型：只暴露需要的列（推荐，可含 TBNAME 与标签列）
CREATE TOPIC alarm_topic AS SELECT ts, level, msg, TBNAME, device FROM alarms;

-- 2) 整库型：订阅库内全部表数据 + 元数据变更（建表/删表也推送）
CREATE DATABASE demo_tmq VGROUPS 1 WAL_RETENTION_PERIOD 3600;  -- 订阅前提：WAL 保留
CREATE TOPIC db_topic WITH META AS DATABASE demo_tmq;
```

## 完整流程（实测可用）

环境：TDengine 3.4.2.8 + taosws 0.7.0（WebSocket，无需本地客户端）。
完整可运行代码见 `scripts/subscription_examples.py`。

```python
import taosws   # pip install taos-ws-py

# 1) 准备：库需开 WAL 保留，否则订阅消费不到数据
conn = taosws.connect("ws://root:taosdata@127.0.0.1:6041/demo_tmq")

# 2) 创建消费者：WS 方式必须带 td.connect.websocket.* 配置（见下方"坑"）
consumer = taosws.Consumer({
    "td.connect.websocket.scheme": "ws",
    "td.connect.ip": "127.0.0.1",
    "td.connect.port": "6041",
    "td.connect.user": "root",
    "td.connect.pass": "taosdata",
    "group.id": "etl_group_1",
    "auto.offset.reset": "latest",      # earliest=回放 / latest=只看新数据
    "enable.auto.commit": "true",
})
consumer.subscribe(["demo_tmq_topic"])

# 3) 轮询消费
while True:
    message = consumer.poll(timeout=1.0)   # 秒；超时返回 None
    if message is None:
        continue                            # 常规心跳间隙
    for block in message:                   # 一条消息可能含多个数据块
        rows = block.fetchall()             # 行为 tuple；ts 是 datetime
        for ts, level, msg, tbname, device in rows:
            print(ts, level, msg, tbname, device)

# 4) 收尾（或进程退出前）
consumer.unsubscribe()
consumer.close()
```

> 推荐用封装：`TdClient.consumer({...})` 自动注入 WS 连接配置，
> 只需给 `group.id` 等业务键。

## 消费语义与坑（实测）

1. **Consumer 默认走原生库**：不配 `td.connect.websocket.scheme: "ws"` 会报
   `Could not open library: libtaos.so`——容器/远程环境必须显式走 WS 配置
   （或用 `TdClient.consumer()`）。
2. **`latest` 的起点在首次 poll 时确定**：订阅后、首次 poll 前写入的数据会被
   跳过。实时消费的标准姿势是**订阅后先 `poll` 一次触发分区分配，再写入**。
3. **`earliest` + 新消费组 = 全量回放**：重放 WAL 保留窗口
   （`WAL_RETENTION_PERIOD`，秒）内的全部数据；窗口外的旧数据不可回放。
4. **DROP TOPIC 需等消费组释放**：消费端 close 后服务端保留订阅状态数秒，
   立刻 `DROP TOPIC` 报 `0x03EB Topic subscribed cannot be dropped`，重试即可。
5. **删库前先删主题**：主题存在时 `DROP DATABASE` 会失败。
6. 消费到的 `ts` 是 tz-aware `datetime`（Asia/Shanghai），与查询路径的字符串形式不同。
7. `read_timeout` 对订阅连接不生效（连接器行为），长消费循环无需担心超时。

## 消费者配置项

| 配置键 | 说明 |
| --- | --- |
| `td.connect.websocket.scheme` | **WS 必填** `"ws"`（否则找 libtaos.so） |
| `td.connect.ip` / `td.connect.port` / `td.connect.user` / `td.connect.pass` | 服务端与账号（port=6041） |
| `group.id` | 消费组；同名组分摊分区、共享进度 |
| `auto.offset.reset` | 无位点时起点：`earliest` / `latest` |
| `enable.auto.commit` | 自动提交位点（演示用 true；关键业务建议 false + 手动 `commit(message)`） |
| `msg.with.table.name` | 消息携带子表名 |
| `client.id` | 客户端标识（排障用） |

## 主题管理 API

```python
consumer.subscribe(["topic_a", "topic_b"])   # 订阅（可多个）
consumer.unsubscribe()                        # 取消订阅
consumer.list_topics()                        # 列主题；实测返回 list[str]，需订阅后调用
consumer.assignment()                         # 分区分配详情（TopicAssignment: topic()/assignments()）
consumer.commit(message)                      # 手动提交位点（配合 enable.auto.commit=false）
consumer.seek(assignment, offset)             # 回溯指定位点（重放/跳过）
consumer.close()                              # 关闭（自动取消订阅）
```

服务端运维 SQL：

```sql
SHOW TOPICS;              -- 查看主题
SHOW CONSUMERS;           -- 查看消费组与位点
DROP TOPIC topic_name;    -- 删主题（需无活跃订阅）
```

## 生产建议

- 报警推送：`auto.offset.reset=latest` + 写入端幂等（同 ts 覆盖），重复消费安全；
- 增量 ETL：`earliest` 首启回放 + 自动提交 + 落库去重；
- 关键业务手动 `commit(message)`，处理成功才提交，失败可 `seek` 回退重放；
- 消费循环放独立线程/进程，`poll(timeout=1)` 控制节奏，别用 0 忙转；
- 库的 `WAL_RETENTION_PERIOD` 按最大可容忍回放时长设置（默认 3600s，占用磁盘）。
