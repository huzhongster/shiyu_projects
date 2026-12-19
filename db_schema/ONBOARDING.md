# 新业务线一键接入指南（Onboarding）

> 目标读者：把本项目代码迁移到**新业务**的工程师 —— 新业务在 InfluxDB 里有新的
> bucket / MQTT topic，或在 MySQL 里有新的数据库和表。
>
> 核心思路：**schema JSON 是唯一真相源**。只要新业务的 schema JSON 进入
> `skills/influxdb-skill/schema/` 或 `skills/mysql-skill/schema/`，运行时代码、
> 参考文档、DDL 校验就全部自动跟上，**无需改业务代码**。

一键工具：`db_schema/onboard_line.py`（下文简称 `onboard`）。

---

## 0. 前置条件

| 依赖 | 说明 |
| --- | --- |
| Python 环境 | conda `shiyu`（含 `influxdb-client`、`pymysql`） |
| InfluxDB 在线（场景 A） | 可达的新 bucket；连接参数走 env `INFLUXDB_URL / INFLUXDB_TOKEN / INFLUXDB_ORG`，未设置时自动复用 `skills/influxdb-skill/scripts/influx_client.py` 的内置默认值 |
| MySQL 在线（场景 B） | 目标库已建好表；连接参数以项目 `.env`（`core.config_manager`）打底，`--host/--port/--user/--password/--db` 可逐项覆盖 |
| models 源码（场景 C） | 新业务已写好 `CREATE TABLE` 常量的 Python 文件 |

所有命令都在项目根目录执行。

---

## 场景 A：新 InfluxDB 产线（新 bucket / 新 topic）

```bash
python db_schema/onboard_line.py influx \
  --line door_line \                     # 产线 ID（JSON 文件名，蛇形命名）
  --bucket door_line_data \              # 新 bucket 名
  --aliases 门板线,door \                 # 别名（中文/缩写，运行时可用来解析产线）
  --description "门板装配线" \
  --topic-prefix factory2/door \         # MQTT topic 前缀（写入 mqtt_topic 推断）
  --start -90d                           # 自省回看窗口，默认 -365d
```

工具会**直连在线 InfluxDB 自省**：

- `schema.measurements / measurementTagKeys / measurementFieldKeys` 枚举
  measurement、tag、field（老版本 Flux 无 `start` 参数时自动降级重试）；
- `first() + pivot` 抽样一行推断每个 field 的类型（int/float/bool/string）；
- 公共 tag = 所有 measurement 的交集；retention 从 bucket 元数据读取；
- 生成 `skills/influxdb-skill/schema/door_line.json`（`default: false`，
  字段 semantics 为占位文案，**随后人工补充字段含义**）。

一步到位连文档带校验：命令默认在生成 JSON 后自动执行 `docs` 子命令
（重新生成 `reference/schema-*.md` + `_README.md` 索引 + 跑 `validate_schema.py`）。
加 `--no-docs` 可跳过。

### 无在线库时（离线迁移）

新环境拿不到在线库时，可从旧环境拷贝同名 JSON，或用拓扑/md 重提取：

```bash
python db_schema/extract_influx_schema.py   # 从拓扑+md 重建
```

### 接入后自动生效的部分（零代码）

| 消费方 | 效果 |
| --- | --- |
| `seat_lines_config.LINE_CONFIG` | **动态注册**：新 JSON 落盘即出现在注册表（`scm_events` 等事件流域自动排除） |
| `db_schema.load_influx_schema / get_measurement_fields / resolve_bucket` | 按产线名/别名/bucket 解析 |
| `reference/schema-{line}.md`、`_README.md` 索引 | 自动生成/更新 |

仍需人工做的：

1. 补齐 JSON 里 `field_semantics` / 字段 `meaning`（占位文案替换成真实含义）；
2. 若产线有设备拓扑，放一份 `{line}_topology.json` 到 `skills/_shared/`
   （`LINE_CONFIG` 的 `topology_path` 会自动指向它）；
3. 跑一遍 `python db_schema/gen_references.py` 让文档吸收补充。

---

## 场景 B：新 MySQL 业务域（在线自省已有库）

```bash
python db_schema/onboard_line.py mysql \
  --domain door_demo \                   # 域名（JSON 文件名）
  --db door_business \                   # 新库名（连接参数默认取 .env，可 --host 等覆盖）
  --tables "door_orders,door_parts"      # 可选：只收录指定表，默认全库
```

生成 `skills/mysql-skill/schema/{domain}.json`，DDL 来自
`SHOW CREATE TABLE` **逐字节等价**；列/索引/表注释来自 `information_schema`。

## 场景 C：新 MySQL 业务域（解析 models 源码）

新业务按本项目惯例先写 models 文件（`CREATE TABLE` 字符串常量）：

```bash
python db_schema/onboard_line.py mysql \
  --domain door_demo \
  --files production_scm/door_models.py   # 逗号分隔多个文件
```

### 接入后自动生效 / 需要人工做的

自动：`get_table_ddl('door_orders')`、`get_table_columns`、`get_table_domain`
立即可用；`reference/`、`generated/{domain}.sql`（DBA 建库脚本）自动生成。

人工（仅当**运行时**需要建表/校验 DDL 时）：

1. 在业务代码里用**委托宏**引用 DDL（不要复制字符串）：

   ```python
   from db_schema import get_table_ddl as _gtd
   CUR.execute(_gtd("door_orders"))
   ```

2. 把 models 文件登记进 `db_schema/extract_mysql_ddl.py`
   的 `DOMAIN_FILES`（供后续批量重提取与"源码↔JSON 逐字节校验"）。

---

## 校验与回滚

```bash
# 一致性校验（0 错误为通过；默认产线唯一性/跨域表重名/源码委托都在检查范围）
python db_schema/validate_schema.py

# 单测（37 项，覆盖 loader/委托/动态注册）
python -m pytest tests/test_db_schema.py -q

# 回滚一个误接入的产线/域
rm skills/influxdb-skill/schema/{line}.json    # 或 skills/mysql-skill/schema/{domain}.json
python db_schema/onboard_line.py docs   # 重新生成文档并校验
```

删除 JSON 后 `LINE_CONFIG` / `get_table_ddl` 立即不再暴露该产线/域
（loader 有 `lru_cache`，长驻进程需重启或调用 `db_schema.clear_cache()`）。

---

## Docker 迁移注意

- schema JSON 随镜像打包（见 `DOCKER_DEPLOY.md` "数据库 Schema 真相源" 一节），
  新增 JSON 后**重新 build 镜像**即可带入容器；
- 容器内连接参数走环境变量（`INFLUXDB_*`、MySQL 相关 env），
  `onboard` 的在线模式在容器外执行更直观，产物随代码/镜像分发。

## 已验证的端到端路径（本机）

1. `influx --line demo_line --bucket foam_line_data`：14 measurements 自省成功，
   `LINE_CONFIG`/`list_lines` 即刻包含 `demo_line`，validator 0 错误；
2. `mysql --domain onboard_demo --db _onboard_demo`（临时库 2 表）：
   `get_table_ddl/get_table_columns/get_table_domain` 即刻可用；
3. `mysql --domain door_demo --files …`：models 解析模式同样可用；
4. 以上均为演示数据，验证后已全部清理并恢复基线。
