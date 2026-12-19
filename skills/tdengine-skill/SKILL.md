---
name: tdengine
description: >-
  使用 Python 操作 TDengine 3.x 时序数据库（默认 taosws / taos-ws-py，走 WebSocket 6041
  端口，无需本地 TDengine 客户端，Docker/远程首选）。当用户需要：连接 TDengine；创建数据库/
  超级表(STABLE)/子表/标签(TAGS)/JSON 标签；写入或批量写入设备时序数据（SQL、STMT2 参数绑定、
  schemaless 行协议及 OpenTSDB JSON/Telnet 多协议）；数据订阅（TMQ 主题/消费组、实时消费与
  回放）；req_id 链路追踪；查询读数；按时间范围取数；按标签或普通列条件取数；排序取最新 N 条、
  分页；降采样与聚合（INTERVAL/SLIDING、AVG/MAX/MIN/SUM）；缺失填充 FILL；取最新值
  LAST/LAST_ROW；均匀采样 SAMPLE；TOP/BOTTOM/TAIL；时间加权平均 TWA；时间点插值 INTERP；
  或经 SQLAlchemy/pandas read_sql 读取 DataFrame 时，使用此技能。
---

# TDengine 3.x（Python / taosws）

## 技术选型（默认）

- 默认使用 **WebSocket 连接**：`pip install taos-ws-py`，`import taosws`，端口 **6041**，
  **无需**安装 TDengine 客户端，是 Docker、容器、远程服务器的首选。
- 原生 `taos`（端口 6030）仅在同机已装客户端时考虑，不作为默认。
- 数据模型：**一个采集点一张子表**，超级表定义普通列 + 标签(TAGS)，首列必须为 TIMESTAMP。

## 安装

```bash
pip install taos-ws-py pandas
```

## 快速开始

优先使用封装 `scripts/td_client.py`（自动重连、自动类型推断、读 pandas）：

```python
from datetime import datetime
import sys, os
sys.path.insert(0, os.path.join("path", "to", "scripts"))
from td_client import TdClient

with TdClient(host="127.0.0.1") as c:
    c.execute("CREATE DATABASE IF NOT EXISTS power")
    c.execute("USE power")
    c.execute("CREATE STABLE IF NOT EXISTS meters(ts TIMESTAMP, current FLOAT, voltage INT) "
              "TAGS(groupid INT, location BINARY(64))")
    c.insert_rows("meters", "d1001", [2, "Shanghai"], [
        (datetime(2026, 9, 28, 10, 0, 0), 10.3, 219),
        (datetime(2026, 9, 28, 10, 0, 1), 10.5, 220),
    ])
    df = c.query_df("SELECT ts, current, location FROM meters")
    print(df)
```

## 核心任务速查

**建库 / 建超级表**（DDL 用 `execute`）：

```python
c.execute("CREATE DATABASE IF NOT EXISTS power KEEP 365 PRECISION 'ms'")
c.execute("USE power")
c.execute("CREATE STABLE IF NOT EXISTS meters(ts TIMESTAMP, v FLOAT) TAGS(gid INT, loc BINARY(64))")
```

**存数（写入）**：批量优先 STMT2 参数绑定，不拼接 SQL。

```python
c.insert_rows("meters", "d1", [1, "A"], rows)            # 单子表，自动建表
c.insert_many("meters", [{"table": "d1", "tags": [...], "rows": rows}, ...])  # 多子表
```

**取数（读）**：

```python
c.query_tuples("SELECT * FROM meters WHERE ts >= '2026-09-28 10:00:00' AND ts < '2026-09-28 11:00:00'")
c.query_dicts("SELECT * FROM meters WHERE location = 'Shanghai' AND voltage > 220")
c.query_tuples("SELECT * FROM meters ORDER BY ts DESC LIMIT 5")   # 最新 5 条
c.query_df("SELECT location, AVG(current) FROM meters GROUP BY location")
```

**采样 / 降采样 / 插值**：

```sql
-- 固定窗口降采样
SELECT _wstart, AVG(current), MAX(voltage) FROM meters
WHERE ts >= '2026-09-28 10:00:00' AND ts < '2026-09-28 11:00:00' INTERVAL(1m);
-- 滑动窗口 + 缺失填充
... INTERVAL(1m) SLIDING(30s) FILL(PREV);
-- 每设备最新值
SELECT TBNAME, LAST_ROW(current) FROM meters PARTITION BY TBNAME;
-- 均匀抽点 / 时间点插值
SELECT SAMPLE(current, 10) FROM meters;
SELECT _irowts, INTERP(current) FROM meters RANGE('2026-09-28 10:00:00','2026-09-28 10:00:09') EVERY(1s) FILL(LINEAR);
```

## 资源导航

详细内容按需读取，避免一次性加载全部：

| 任务 | 读取 references | 运行 scripts |
| --- | --- | --- |
| 安装/连接/DSN/重连/排错/SQLAlchemy | `references/connection.md` | `python scripts/td_client.py` |
| 建库/超级表/子表/标签/数据类型 | `references/schema.md` | — |
| 各类写入（SQL/STMT2/schemaless 多协议/JSON 标签/req_id） | `references/write.md` | `python scripts/write_examples.py` |
| 时间范围/条件/排序/分页/聚合分组/子查询/JSON 标签查询 | `references/query.md` | `python scripts/query_examples.py` |
| 降采样/FILL/LAST_ROW/SAMPLE/TOP/TWA/INTERP | `references/sampling.md` | `python scripts/sampling_examples.py` |
| 数据订阅（TMQ 主题/消费组/实时消费/回放） | `references/subscription.md` | `python scripts/subscription_examples.py` |
| 端到端最小闭环 | — | `python scripts/quickstart.py` |
| 一键自测 / 部署后健康检查 | — | `python scripts/run_all.py [host]` |

脚本支持传主机参数：`python scripts/quickstart.py 192.168.1.10`；
`run_all.py` 依次跑自检→冒烟→写入→查询→采样→订阅全部示例，任一失败退出码非 0，示例数据写入 `demo_*` 库可重复执行。

## 关键规则与易错点

1. **默认 WebSocket(6041)**：连不上先查容器端口映射 `-p 6041:6041`、taosAdapter、防火墙。
2. **写入用 STMT2 参数绑定批量写**，不要手工拼 INSERT（防注入、避免时间/浮点转义错误）。
3. **时间戳列只有 millis/micros/nanos 整数形式**；`datetime` 先转毫秒 `int(dt.timestamp()*1000)`（封装已处理）。
4. `TaosResult` 是**一次性迭代器**，需复用先 `list(res)`。字段元信息**版本相关**（taosws 0.7.x 实测：`field_count` 是属性，而 `TaosField.name` 是**方法**要加括号）——优先用封装 `query_dicts/query_df`，免受此坑。
5. 时间范围用**左闭右开**；查询务必带时间范围；分页/取最新务必 `ORDER BY`；`PARTITION BY` 后接 `LIMIT` 是**全局语义**（不是每分区 N 条）。
6. 同子表 + 同时间戳重复写入会**覆盖**（写入幂等，失败重试相对安全）。
7. 时差 8 小时：连接指定 `timezone="Asia/Shanghai"`，或统一传 UTC。
8. taosws `conn.query()` 路径返回的 TIMESTAMP 是**字符串**（如 `'2026-09-28 10:00:00 +08:00'`）；游标路径才返回 `datetime`。需 datetime 就在 Python 侧解析。
9. 3.x JOIN 必须含**主时间戳相等条件**；“维表按标签 JOIN”不支持——维度属性建模为 TAGS（详见 `references/query.md`）。
10. `meta` 等是**保留关键字**，作表名时 CREATE 能过、INSERT 报 `0x0216`，避开即可。更多错误码见 `references/connection.md` 速查表。
11. **vnode 配额**：单机 dnode vgroup 总数有上限（本机 13）。建库报 `0x03BA Vnodes exhausted` 时 `SHOW VGROUPS` 检查并清理；测试库建库用 `VGROUPS 1`。
12. **数据订阅（TMQ）**：`taosws.Consumer` 必须配 `td.connect.websocket.*` 走 WS（否则找 libtaos.so），用 `TdClient.consumer()` 自动注入；`latest` 起点在**首次 poll** 时确定，订阅后先 poll 再写入；库需 `WAL_RETENTION_PERIOD>0`；删库前先删主题（`0x03EB` 需重试）。详见 `references/subscription.md`。
13. **JSON 标签**：只能做标签；写入用 SQL 字面量（0.7.0 `json_to_tag` 有 bug 勿用）；`meta->'key'` 显示带引号、WHERE 过滤用裸值；无 `->>`/`JSON_*`。详见 write.md / query.md JSON 小节。
