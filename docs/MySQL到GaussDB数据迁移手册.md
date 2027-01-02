# MySQL → GaussDB 数据迁移操作手册

> **业务边界说明**：本文出现的 `jac_paint` / `jac_paint_mes` / `jac_paint_agent` 均为**历史部署的数据库/schema 名称**，仅为迁移兼容而保留，不代表当前业务范围。当前知识库、图谱、PFMEA 与质量追溯业务对象为**车门拧紧**（见《车门拧紧域数据契约》）；涂装数据仅用于**设备预测性维护（PdM）**。
>
> 适用：本项目（江淮涂装 MES + Agent 归档库）从 MySQL 8 迁到 GaussDB/openGauss，
> 目标库为 **M 兼容模式** 的单库多 schema 结构。
>
> 工具：全量/首次迁移用 `tools/migrate_to_gaussdb.py`；近期表结构/数据增量同步用 `tools/sync_recent_changes_to_gaussdb.py`。
> 设计背景见 `docs/多数据库兼容开发规范.md`。

## 0. 先搞清楚要迁什么

| MySQL 侧 | GaussDB 侧 | 表数 |
|---|---|---|
| 数据库 `jac_paint_mes` | schema `jac_paint_mes` | 24 |
| 数据库 `jac_paint_agent` | schema `jac_paint_agent` | 82（截至 2026-12-28，含 warning/nonprod/tightening/supplier_profile 近期 23 张表） |

两个 schema 在**同一个 M 兼容库**里（默认库名 `jac_paint`）。为什么必须 M 兼容：
业务 SQL 里用了反引号、`IF()`、`LIMIT` 子句、`ON DUPLICATE KEY UPDATE`、`DATE_ADD`，
只有 M 兼容模式认这些写法。

## 1. 判断该用哪条路

```
MySQL 与 GaussDB 之间网络可达？
├─ 是 → A. 直连搬运（一条命令，最省事）
└─ 否 → B. 离线中转（导出成文件 → 搬文件 → 导入）
```

本项目开发机**属于"否"**：能连 `127.0.0.1:3306`，连不上 `10.120.35.2:8000`，
所以下面的 B 才是本地能跑通的路径。

---

## 2. 路线 A：直连搬运

```bash
# ① 体检：两边连通性 + 目标库是不是 M 兼容
python tools/migrate_to_gaussdb.py --precheck \
    --host 10.120.35.2 --port 8000 --user root --db jac_paint

# ② 建库 / 建 schema / 建表 / 建索引
python tools/migrate_to_gaussdb.py --ddl --host 10.120.35.2 --db jac_paint

# ③ 搬数据（按主键分批，610 万行级别以下都够用）
python tools/migrate_to_gaussdb.py --data --batch 2000 --host 10.120.35.2 --db jac_paint

# ④ 把自增计数器推到 max(主键)+1（这一步漏了，服务起来第一条 INSERT 就撞主键）
python tools/migrate_to_gaussdb.py --reset-autoinc --host 10.120.35.2 --db jac_paint

# ⑤ 逐表比对行数
python tools/migrate_to_gaussdb.py --verify --host 10.120.35.2 --db jac_paint --json /tmp/verify.json
```

一条龙（= ②③④⑤）：`--all`。

口令来源优先级：`--password` > 环境变量 `JAC_GAUSSDB_PASSWORD` > 交互式输入。
**只有真正连 GaussDB 时才会问口令**，`--ddl --dry-run` 之类不会卡住你。

---

## 3. 路线 B：离线中转（本项目实际用法）

### 3.1 MySQL 侧：导出

```bash
python tools/migrate_to_gaussdb.py --dump-dir ./dump_20261209
```

- 只连 MySQL，**不需要 GaussDB 凭据**；
- 产物是纯文件，可 `scp` / `rsync` / U 盘搬运；
- 想先看看规模：加 `--dry-run`（只统计行数，不写文件）。

实测（本项目当前数据）：**59 张表 / 608,953 行 / 压缩后约 32.5 MB**（含
`jac_pfmea_record`、`jac_fmea_extract_job`、`jac_fmea_extract_candidate`、
`jac_fmea_audit`、`jac_fmea_graph_sync` 五张 PFMEA 表与 KB 文档/分片表）。
历史 MySQL 库里的 `FULLTEXT ... WITH PARSER ngram` 会被自动剔除，避免离线产物
带入 GaussDB 无法执行的全文索引语法。

### 3.2 产物目录长什么样

```
dump_20261209/
├── manifest.json                     ← 机器读的唯一权威元数据
├── SHA256SUMS                        ← 完整性校验（sha256sum -c 可直接用）
├── jac_paint_mes/
│   ├── _schema.sql                   ← 人读的建表脚本（可 review、可入库）
│   ├── jac_alarm_event.jsonl.gz
│   └── ...
└── jac_paint_agent/
    ├── _schema.sql
    └── ...
```

`manifest.json` 每张表记录：列名与列类型、主键、行数、数据文件名、字节数、
以及**完整 DDL 语句列表**（`CREATE TABLE` + 带表名前缀的 `CREATE INDEX[UNIQUE]`
\+ `COMMENT ON TABLE/COLUMN`）。导入只认这份清单，`_schema.sql` 只是给人看的。

数据是 `jsonl.gz`：一行一行的 JSON 数组，元素顺序与 `columns` 一致。编码规则
（`_encode_value`）：

| MySQL 值类型 | 落盘形态 | 为什么 |
|---|---|---|
| `NULL` | JSON `null` | —— |
| `INT/BIGINT` | JSON 整数 | —— |
| `DECIMAL` | **字符串** | 转 float 会丢精度（金额/比值会变） |
| `DATETIME/DATE/TIME` | ISO 文本 | 按文本下发由 M 兼容库隐式转换 |
| `TIME`（pymysql 读成 `timedelta`） | `HH:MM:SS`（可 `>24h`、可负） | `str(timedelta)` 给的是 `1 day, 2:03:04`，PG 不认 |
| `BLOB/BINARY` | `{"$b64": "..."}` | 避免与普通字符串混淆 |

### 3.3 搬到 GaussDB 侧

```bash
scp -r ./dump_20261209 user@gaussdb-host:/tmp/

# 到对端先校一下，搬输了半截能立刻发现
cd /tmp/dump_20261209 && sha256sum -c SHA256SUMS
```

> `--load-dir` 会自动再校一次（清单里没有 `SHA256SUMS` 的旧产物会跳过），
> 不符直接终止，不会写半张表。

### 3.4 GaussDB 侧：导入

```bash
# 先演练：只检查清单与文件是否齐全，不连库、不问口令
python tools/migrate_to_gaussdb.py --load-dir /tmp/dump_20261209 --dry-run

# 正式导入
python tools/migrate_to_gaussdb.py --load-dir \
    --host 10.120.35.2 --port 8000 --user root --db jac_paint
```

导入会按顺序做四件事：

1. 目标库不存在就建（`CREATE DATABASE ... DBCOMPATIBILITY='M' TEMPLATE=templatem`，
   退化为不带模板；**绝不会**降级成 A/B 兼容 —— 那会让反引号直接语法错）；
2. 逐 schema `CREATE SCHEMA IF NOT EXISTS`；
3. 逐表建表（已存在的表默认沿用，不重建）+ 建索引 + 写 `COMMENT ON`；
4. 灌数据，然后把自增计数器推到 `max(主键)+1`；最后打印每个表的写入行数。

目标库名默认取清单里记录的值，`--db` 可覆盖。

### 3.5 现场专用：`tools/load_dump_to_gaussdb.py`

上面那条命令需要整份仓库（它要 `core/db_driver.py` + `config/`）。现场只给你一个
压缩包、一台装了 `psycopg2` 的机器时，用这个**独立脚本**更省事：

```bash
pip install psycopg2-binary          # 唯一依赖

# 产物：目录或 tar.gz 都行（压缩包自动解到临时目录，跑完删掉）
python load_dump_to_gaussdb.py --dump-dir jac_dump_20261209.tar.gz --dry-run
python load_dump_to_gaussdb.py --dump-dir jac_dump_20261209.tar.gz

# 复核 / 重灌
python load_dump_to_gaussdb.py --verify-only
python load_dump_to_gaussdb.py --truncate          # 清空数据后重灌（保表）
```

与 3.4 的差异：

| | `migrate_to_gaussdb.py --load-dir` | `load_dump_to_gaussdb.py` |
|---|---|---|
| 依赖 | 需要整个仓库 | 只要 `psycopg2` + 产物目录 |
| 连接配置 | CLI 参数 / 环境变量 | **写死在脚本顶部**（生产值） |
| 目标库 | 清单里的库名 | 固定 `jac_paint_agent`，不存在自动建 M 兼容库 |
| 建索引时机 | 建表时一起建 | **写完数据再建**（60 万行快很多） |
| 写入方式 | `executemany` 逐条 | `execute_values` 多行 VALUES（`--no-fast` 可退回） |

> 连接值在文件头 `GAUSS_HOST/PORT/USER/PASSWORD/DB` 五常量，换环境直接改这五行。

**自增计数器怎么重置（现场踩过）**：M 兼容库的 `AUTO_INCREMENT` 列背后是序列，
`ALTER TABLE ... ALTER COLUMN id RESTART WITH n` 会报
`42601 syntax error at or near "RESTART"`（那是 identity 列的 PG 语法）。脚本现在
按能力探测，依次尝试：

```
ALTER TABLE `schema`.`<table>` AUTO_INCREMENT = n   -- 现场实测唯一可用
ALTER SEQUENCE `schema`.`<table>_<col>_seq` RESTART WITH n   -- 非 M 模式兜底
SELECT setval('schema.<table>_<col>_seq', n, false)          -- 非 M 模式兜底
ALTER TABLE `schema`.`<table>` ALTER COLUMN `id` RESTART WITH n   -- identity 列
```

序列名分别从 `pg_get_serial_sequence()`、`information_schema.columns.column_default`、
`pg_class(relkind='S')` 三处探测；都找不到就判定“这列不是自增列”**直接跳过**——
重置失败只打警告，**不会中断导入**（数据已经写进去了）。

---

## 4. 常用参数

| 参数 | 作用 | 注意 |
|---|---|---|
| `--only mes\|archive\|both` | 只迁一个命名空间 | 默认 `both` |
| `--tables a,b,c` | 只处理指定表 | 用于补迁单表 |
| `--batch 5000` | 每批行数 | 越大越快、内存越高（导出默认 2000） |
| `--truncate` | 灌数据前清空目标表 | **会删数据** |
| `--force` | 已存在的表也 DROP 重建 | **会删数据+结构** |
| `--keep-going` | 单表失败不中断整轮 | 生产首次迁移建议加 |
| `--dry-run` | 不写任何东西 | 导出/导入都支持 |
| `--json PATH` | `--verify` 明细写文件 | —— |

`--dump-dir` / `--load-dir` 与 `--ddl/--data/--verify` **互斥**（工具会直接报错），
避免"以为同步了、其实只跑了一半"。

---

## 5. 迁移后必须做的三件事

```bash
# ① 行数对账
python tools/migrate_to_gaussdb.py --verify --host 10.120.35.2 --db jac_paint

# ② 切配置：让服务连 GaussDB（详见 docs/环境配置说明.md §8）
export JAC_DB_DIALECT=gauss
export JAC_DB_HOST=10.120.35.2 JAC_DB_PORT=8000
export JAC_DB_USER=root JAC_DB_PASSWORD='...'
export JAC_GAUSS_DB_NAME=jac_paint
export JAC_DB_SCHEMA=jac_paint_agent          # 归档库默认 schema
export JAC_ARCHIVE_DB_SCHEMA=jac_paint_agent
export JAC_DB_SEARCH_PATH=jac_paint_agent,jac_paint_mes,public

# ③ 起服务，确认启动日志里 namespace / 建表数量对得上
python server.py
#   期望：归档库初始化完成 | db=jac_paint_agent 建表 81 张，失败 0 张
```

`ensure_search_path()` 会在启动时把 `search_path` 设好并**校验
`current_schema()`**，对不上直接报错 —— 这是为了防止"连上了但写到 public
里去了"这种最难查的故障。

### 5.1 软删表的活跃唯一索引迁移与校验

`jac_conversation.thread_id` 与 `jac_pfmea_record.fm_id` 带逻辑删除，唯一性只约束
`is_deleted = 0` 的活跃行。**GaussDB M 兼容模式不支持部分索引 `WHERE` 语法**
（会报 `syntax error at or near "WHERE"`），也不支持表达式索引，因此 GaussDB 侧使用
存储生成列 `active_thread_id` / `active_fm_id`（活跃行=业务键，软删行=NULL）上的
普通唯一索引；MySQL 8.0.13+ 继续使用 `((CASE WHEN is_deleted = 0 THEN key ELSE NULL END))`
函数唯一索引。迁移/同步工具会去掉旧的严格唯一索引并生成新索引：

- `migrate_to_gaussdb.py`：`build_table_ddl` / `build_index_ddl` 剔除旧严格唯一/函数
  表达式索引，追加活跃唯一索引部分 DDL；可先 `--ddl --dry-run --only archive` 查看。
- `init_features_gaussdb.py` / `init_fmea_gaussdb.py`：先建
  `jac_conversation_uk_thread_active` / `jac_pfmea_record_uk_fm_active`，确认存在后
  才删除旧索引 `jac_conversation_uk_thread_id` / `jac_pfmea_record_uk_fm_id`。
- `sync_recent_changes_to_gaussdb.py`：`--check-schema` 会检查活跃索引是否存在且旧
  严格索引已清理；正式同步时先确认活跃索引，再删陈旧的旧索引。
- 应用启动 `ensure_active_unique_indexes()` 也会做幂等迁移：先建新索引并校验，再删
  旧索引；若存量有重复活跃行导致创建失败，只告警并保留旧索引，不阻断启动。

迁移后校验（GaussDB）：

```sql
SELECT schemaname, tablename, indexname, indexdef
FROM pg_indexes
WHERE indexname IN (
  'jac_conversation_uk_thread_active', 'jac_conversation_uk_thread_id',
  'jac_pfmea_record_uk_fm_active', 'jac_pfmea_record_uk_fm_id'
);
-- 期望：只有 *_active，且列名为 active_thread_id / active_fm_id；旧严格索引不存在

-- 若活跃索引建不起来，先查重复活跃行并清理：
SELECT thread_id, COUNT(*) FROM jac_paint_agent.jac_conversation
WHERE is_deleted = 0 GROUP BY thread_id HAVING COUNT(*) > 1;
SELECT fm_id, COUNT(*) FROM jac_paint_agent.jac_pfmea_record
WHERE is_deleted = 0 GROUP BY fm_id HAVING COUNT(*) > 1;
```

> MySQL 侧本地/测试库也必须是 **8.0.13+**（当前镜像 8.0.36）；低版本建不了函数唯一
> 索引，启动只会告警并保留旧索引，需升级或由应用层兜底。

---

## 6. 重跑与增量

完整首次迁移仍用 `migrate_to_gaussdb.py`；**近期表变更/增量数据**使用专用工具
`tools/sync_recent_changes_to_gaussdb.py`（默认 29 张近期变更表，按依赖顺序）：

```bash
# 1) MySQL 侧导出近期变更表（不连 GaussDB）
python tools/sync_recent_changes_to_gaussdb.py --dump-only \
    --dump-dir db_dump/recent_20261227

# 2) 目标机离线演练（不连目标库）
python tools/sync_recent_changes_to_gaussdb.py --load-only \
    --dump-dir db_dump/recent_20261227 --dry-run

# 3) 目标机只读 schema 校验（缺表/缺列/缺索引返回非 0，不写任何 DDL/数据）
python tools/sync_recent_changes_to_gaussdb.py --load-only --check-schema \
    --dump-dir db_dump/recent_20261227

# 4) 正式增量同步：自动补表/补列/补索引 + 默认幂等 upsert + 自增重置 + 行数校验
python tools/sync_recent_changes_to_gaussdb.py --load-only \
    --dump-dir db_dump/recent_20261227 --verify
```

近期（2026-12-26/27/28）涉及的 schema 变更包括：
- 新表：`jac_equipment_nonprod_window`、`jac_production_calendar_override`、
  6 张 warning_domains 分域工单/动作表、`jac_tightening_rootcause_analysis`、
  `jac_supplier_profile_snapshot`（全量供应商五维画像快照，2026-12-28 加入默认同步清单）；
- 旧表补列：`jac_warning_ticket` 5 列、`jac_notify_outbox` 16 列、
  `jac_area_silence.domain`、`jac_user.feishu_open_id/dept_name`；
- 索引：`jac_notify_outbox_idx_biz/idx_recipient`、tightening 表索引统一表名前缀。

同步工具已内嵌项目 DDL 声明的最新索引（不读取外部 SQL 文件），并按列指纹去重，
因此即使 MySQL 源库缺少 `jac_notify_outbox_idx_biz/idx_recipient` 或仍使用旧短名
索引，GaussDB 也能补齐且不重复建同列索引。该脚本为独立单文件工具，不导入项目内
其他 Python 模块；运行仅需标准库，连接数据库时使用 `pymysql` / `psycopg2`。
应用启动时 `init_all_tables()` 已调整为先补列再执行索引/注释，避免首次启动漏建
依赖新列的索引。

| 场景 | 做法 |
|---|---|
| 第一次全量 | `migrate_to_gaussdb.py --dump-dir` → `--load-dir` |
| 近期变更增量 | `sync_recent_changes_to_gaussdb.py --dump-only` → `--load-only --verify` |
| 只补某几张表 | `sync_recent_changes_to_gaussdb.py --tables a,b ...` |
| 精确镜像（如旧 `jac_warning_ticket/action` 存在非涂装域残留） | 备份目标表后对指定表加 `--truncate`：`--load-only --dump-dir ... --tables jac_warning_ticket,jac_warning_action --truncate --verify` |
| 只检查不写入 | `--load-only --check-schema --dump-dir ...` |
| 表结构也变了（全量工具） | `migrate_to_gaussdb.py --load-dir X --force --truncate`（DROP 重建） |

离线产物是**快照**，不含 binlog 实时订阅；正式迁移建议在业务低峰做短暂停机或避开写入窗口。

---

## 7. 常见错误对照

| 报错 / 现象 | 原因 | 处理 |
|---|---|---|
| `42601 syntax error at or near "\`"` | 目标库不是 M 兼容（反引号被当标识符） | 换 M 兼容库；`CREATE DATABASE ... DBCOMPATIBILITY='M'` |
| `23505 duplicate key` | 重复导入，或自增未重置 | `--truncate` 后重灌；确认跑过自增重置 |
| `42P01 relation ... does not exist` | schema 不对 / `search_path` 没设 | 检查 `JAC_DB_SCHEMA` / `JAC_DB_SEARCH_PATH` |
| `22007 invalid input syntax for type date` | 时间列落盘格式被改过 | 别手改 jsonl；用工具重新导出 |
| 导入列数不一致报错 | 产物与清单不同步 | 用同一次导出的目录整体搬运 |
| 导出的表数为 0 | `--tables` 名字写错 | 表名以 `information_schema` 为准（都是 `jac_` 前缀） |
| `--load-dir` 提示格式版本不一致 | 导出/导入用了不同版本的工具 | 用同一份代码重新导出 |
| `could not create unique index ... Key (...) is duplicated` / `Duplicate entry ... for key '..._active'` | 存量存在重复活跃行，活跃唯一索引建不起来（迁移会保留旧索引并告警） | 用 §5.1 的 GROUP BY 查询定位并清理重复活跃行后重启/重跑同步 |

## 8. 边界与已知限制

1. **只迁表与数据**，不迁视图/存储过程/触发器（本项目没有）。
2. `FULLTEXT` 索引会被丢弃（GaussDB 无 ngram 全文索引），相关检索走应用层。
3. 索引名统一加表名前缀（PG 索引名以 **schema** 为单位唯一，MySQL 只以表为单位），
   因此迁移后索引名与 MySQL 侧不同——`SHOW INDEX` 类脚本要注意。
4. `ON UPDATE CURRENT_TIMESTAMP` 被去掉：GaussDB 无此语法，需要更新时间的场景
   由应用层显式赋值。
5. binlog 实时订阅未实现；全量迁移用 `migrate_to_gaussdb.py`（快照），近期表结构/数据变更用 `sync_recent_changes_to_gaussdb.py` 做幂等增量同步。
6. 软删表的活跃唯一索引在 GaussDB M 兼容模式使用生成列 + 普通唯一索引（M 模式不支持部分唯一索引 `WHERE`），在 MySQL 8.0.13+ 使用函数唯一索引；旧严格唯一索引在确认新索引存在后才会被删除，迁移失败时保留旧索引（见 §5.1）。
