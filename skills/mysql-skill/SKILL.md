---
name: mysql-skill
description: >
  MySQL 关系型数据库操作技能。支持数据库/表的元数据探查
  （列出数据库、表、字段信息、预览数据），数据的增删查改
  （INSERT/UPDATE/DELETE/SELECT），CSV 导出，以及根据自然语言
  问题自动匹配相关数据库表与字段。内置项目业务表 schema/
  数据字典（auth/quality_control/production_scm/ontology 等九大
  域 57 表的列定义/类型/含义/索引/建表 DDL）。
  内置常用操作脚本；当现有脚本
  无法满足需求时，根据用户意图动态生成 Python/SQL 脚本执行。
license: MIT
allowed_tools:
  - run_in_terminal
  - create_file
  - read_file
---

# MySQL 数据库操作技能

## 技能概述

本技能封装了对 MySQL 关系型数据库的常见运维与数据操作，涵盖：

- **元数据探查**：列出所有数据库、列出指定库下的表、查看表结构（字段/类型/注释）、预览数据。
- **查询 / 读取**：原生 SQL SELECT、便捷过滤查询、COUNT 统计、结果导出 CSV。
- **写入 / 修改**：JSON 单条 INSERT、CSV 批量导入、条件 UPDATE。
- **删除**：条件 DELETE、TRUNCATE 清空表。
- **智能匹配**：根据用户自然语言问题，通过 LLM 自动匹配最相关的数据库表和字段。

优先复用 `scripts/` 下的现成脚本；若脚本无法覆盖用户需求，则**依据用户意图动态生成脚本**并执行。

## 目录结构

```
mysql-skill/
├── SKILL.md                  # 本文件
├── schema/                   # 表结构真相源（JSON，运行时 loader 读取）
│   ├── auth.json / usage.json / conversation.json / device_alarm.json
│   ├── quality_control.json / production_scm.json / ontology.json
│   ├── misc.json / device_docs.json
│   ├── generated/            # 各域建表 DDL（生成物，勿手工编辑）
│   └── _README.md            # 维护方式说明
├── reference/                # 各业务域表结构文档（生成物）
│   └── schema-{domain}.md    # 列定义/类型/含义/索引/外键
├── scripts/                  # 可执行操作脚本
│   ├── mysql_client.py       # 共享连接工具（所有脚本 import 它）
│   ├── manage_db.py          # 元数据探查（库/表/字段/预览）
│   ├── query_data.py         # 查询/读取数据 + CSV 导出
│   ├── write_data.py         # 写入/修改数据（INSERT/UPDATE）
│   ├── delete_data.py        # 删除数据（DELETE/TRUNCATE）
│   ├── match_tables.py       # 自然语言 → 表/字段智能匹配（LLM 驱动）
│   └── requirements.txt      # 依赖
└── data/                     # 输入/输出数据文件
    └── README.md
```

## 项目业务表数据字典

本项目自建业务表共九域 57 表（真相源 `schema/*.json`，人读文档
`reference/schema-{domain}.md`）。**写 SQL 前先查字典**，确认表名、
列含义与索引：

| 域 | 文档 | 内容 |
|---|---|---|
| auth | `reference/schema-auth.md` | 用户/角色/菜单/权限/资产授权/审计（10 表） |
| usage | `reference/schema-usage.md` | LLM 用量计量计费（2 表） |
| conversation | `reference/schema-conversation.md` | 对话归档（1 表） |
| device_alarm | `reference/schema-device_alarm.md` | 指标阈值/报警事件（3 表） |
| quality_control | `reference/schema-quality_control.md` | SPC/能力/规格/报警（7 表） |
| production_scm | `reference/schema-production_scm.md` | 工单/排程/ECN/采购/供应商（13 表） |
| ontology | `reference/schema-ontology.md` | 本体实体/规则/关系/文档（5 表） |
| misc | `reference/schema-misc.md` | 设备台账/每日报警 + aps_* 动态表登记 |
| device_docs | `reference/schema-device_docs.md` | 设备文档（SQLite，仅文档化） |

程序化访问（建表/列信息）用 loader：

```python
import sys; sys.path.insert(0, 'skills/_shared')
from db_schema import get_table_columns, get_table_ddl, get_table_domain
cols = get_table_columns('spc_alarm_events')     # 列定义（含义在 comment）
ddl = get_table_ddl('users')                     # 与源码常量等价的建表 DDL
```

## 连接配置

脚本从环境变量读取配置，未设置时回退到项目 `core/config_manager.py` 的默认值。

| 环境变量 | 默认值 | 说明 |
|----------|--------|------|
| `PLC_DB_HOST` | `127.0.0.1` | 数据库主机 |
| `PLC_DB_PORT` | `3306` | 数据库端口 |
| `PLC_DB_USER` | `root` | 数据库用户 |
| `PLC_DB_PASSWORD` | `123456` | 数据库密码 |
| `PLC_DB_NAME` | `testdb` | 默认数据库名 |

```bash
export PLC_DB_HOST="192.168.1.100"
export PLC_DB_PORT="3306"
export PLC_DB_USER="readonly_user"
export PLC_DB_PASSWORD="your_password"
export PLC_DB_NAME="testdb"
```

> ⚠️ 安全：生产环境请勿硬编码密码，使用最小权限专用账户。读操作使用只读账户。

## 环境准备

```bash
cd skills/mysql-skill/scripts
pip install -r requirements.txt
python3 skills/mysql-skill/scripts/mysql_client.py          # 验证连接
```

## 工作流程

### 步骤 1：识别用户意图

将用户请求归类到以下操作类别：

| 类别 | 关键词 | 使用脚本 |
|------|--------|----------|
| 元数据探查 | 有哪些数据库/表/字段、表结构、字段信息、预览数据 | `manage_db.py` |
| 业务表数据字典 | 某业务表的列/含义/索引、建表 DDL、schema | `reference/schema-{domain}.md` |
| 查询数据 | 查询/SELECT/统计/COUNT/过滤/导出CSV | `query_data.py` |
| 写入数据 | 插入/INSERT/导入/写入/新增 | `write_data.py` |
| 修改数据 | 更新/UPDATE/修改/变更 | `write_data.py` |
| 删除数据 | 删除/DELETE/清空/TRUNCATE | `delete_data.py` |
| 表匹配 | 不确定用哪些表、帮我找相关表、哪个表有XX数据 | `match_tables.py` |

> **注意**：项目自建业务表（见上方"项目业务表数据字典"）的列含义与
> DDL 优先查 `reference/schema-{domain}.md`（离线可用、含中文释义）；
> `manage_db.py` 探查的是**运行库实时结构**，两者应一致（由
> `validate_schema.py` 保证），不一致时以真相源为准并报告。

### 步骤 2：第一次做分析——先用 match_tables.py 探查

> **重要**：当用户提出的问题涉及数据分析，但你不确定该用哪些表时，
> **必须先调用 `match_tables.py`** 探查相关表和字段，再执行后续查询。

**表/字段匹配（LLM 驱动，默认）**
```bash
python3 skills/mysql-skill/scripts/match_tables.py \
    --db testdb --question "查询最近一周OEE六大损失的停机帕累托分析"
```

**表/字段匹配（纯规则，跳过 LLM）**
```bash
python3 skills/mysql-skill/scripts/match_tables.py \
    --db testdb --question "OEE 产能数据" --no-llm
```

输出为 JSON 格式，包含匹配到的表名、相关字段、匹配理由。

### 步骤 3：探查元数据——用 manage_db.py

**列出所有数据库**
```bash
python3 skills/mysql-skill/scripts/manage_db.py list-dbs
python3 skills/mysql-skill/scripts/manage_db.py list-dbs --json
```

**列出指定数据库下所有表**
```bash
python3 skills/mysql-skill/scripts/manage_db.py list-tables --db testdb
python3 skills/mysql-skill/scripts/manage_db.py list-tables --db testdb --json
```

**查看表结构（字段名/类型/是否可空/键/注释）**
```bash
python3 skills/mysql-skill/scripts/manage_db.py describe --db testdb --table oee_daily_summary
python3 skills/mysql-skill/scripts/manage_db.py describe --db testdb --table oee_daily_summary --json
```

**仅输出字段名列表**
```bash
python3 skills/mysql-skill/scripts/manage_db.py fields --db testdb --table oee_daily_summary
```

**获取建表语句**
```bash
python3 skills/mysql-skill/scripts/manage_db.py show-create --db testdb --table oee_daily_summary
```

**获取表行数**
```bash
python3 skills/mysql-skill/scripts/manage_db.py row-count --db testdb --table oee_daily_summary
```

**预览表数据（前 N 行）**
```bash
python3 skills/mysql-skill/scripts/manage_db.py preview --db testdb --table oee_daily_summary --limit 10
python3 skills/mysql-skill/scripts/manage_db.py preview --db testdb --table oee_daily_summary --limit 10 --json
```

### 步骤 4：查询数据——用 query_data.py

**执行任意 SELECT 语句**
```bash
python3 skills/mysql-skill/scripts/query_data.py run \
    --sql "SELECT * FROM testdb.oee_daily_summary LIMIT 10"
```

**便捷过滤查询**
```bash
python3 skills/mysql-skill/scripts/query_data.py filter \
    --db testdb --table oee_daily_summary \
    --where "report_date >= '2026-01-01'" --limit 20
```

**指定字段查询**
```bash
python3 skills/mysql-skill/scripts/query_data.py filter \
    --db testdb --table oee_daily_summary \
    --fields "machine_id,oee,report_date" --limit 20
```

**COUNT 查询**
```bash
python3 skills/mysql-skill/scripts/query_data.py count \
    --db testdb --table oee_daily_summary
python3 skills/mysql-skill/scripts/query_data.py count \
    --db testdb --table oee_daily_summary --where "report_date >= '2026-06-01'"
```

**导出 CSV**
```bash
python3 skills/mysql-skill/scripts/query_data.py run \
    --sql "SELECT * FROM testdb.oee_daily_summary" \
    --csv skills/mysql-skill/data/out.csv
```

**JSON 格式输出**
```bash
python3 skills/mysql-skill/scripts/query_data.py filter \
    --db testdb --table oee_daily_summary --limit 5 --json
```

### 步骤 5：写入/修改数据——用 write_data.py

> ⚠️ 所有写操作需要 `--yes` 确认才会执行。

**单条 INSERT（JSON 数据）**
```bash
python3 skills/mysql-skill/scripts/write_data.py insert \
    --db testdb --table test_table \
    --data '{"name":"test","value":123,"created_at":"2026-01-01"}' --yes
```

**CSV 批量导入（首行为列名）**
```bash
python3 skills/mysql-skill/scripts/write_data.py insert-csv \
    --db testdb --table test_table \
    --file skills/mysql-skill/data/sample.csv --yes
```

**条件 UPDATE**
```bash
python3 skills/mysql-skill/scripts/write_data.py update \
    --db testdb --table test_table \
    --set '{"value":456}' --where "name='test'" --yes
```

**直接执行写 SQL（高级）**
```bash
python3 skills/mysql-skill/scripts/write_data.py exec \
    --sql "INSERT INTO testdb.test_table (name,value) VALUES ('a',1)" --yes
```

### 步骤 6：删除数据——用 delete_data.py

> ⚠️ 删除操作不可逆，必须加 `--yes` 确认。
> 条件删除必须提供 `--where`；清空全表需加 `--truncate`。

**条件删除**
```bash
python3 skills/mysql-skill/scripts/delete_data.py \
    --db testdb --table test_table \
    --where "created_at < '2020-01-01'" --yes
```

**清空全表**
```bash
python3 skills/mysql-skill/scripts/delete_data.py \
    --db testdb --table test_table --truncate --yes
```

**直接执行 DELETE SQL**
```bash
python3 skills/mysql-skill/scripts/delete_data.py exec \
    --sql "DELETE FROM testdb.test_table WHERE id = 1" --yes
```

### 步骤 7：脚本无法满足时——动态生成脚本

当用户需求超出现成脚本能力（例如复杂多表 JOIN、子查询、窗口函数、存储过程调用、
跨库查询等），执行：

1. 先用 `manage_db.py describe --json` 获取相关表结构，用 `match_tables.py` 确认表/字段。
2. 复用 `/skills/mysql-skill/scripts/mysql_client.py` 的 `get_connection()` 获取连接。
3. 在 `scripts/` 或 `data/` 下用 `create_file` 生成一次性脚本，例如：

   ```python
   # /skills/mysql-skill/scripts/_dynamic_task.py
   import sys, os, json, csv
   sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
   from mysql_client import get_connection

   sql = """
   SELECT t1.machine_id, t1.oee, t2.loss_category, SUM(t2.duration_min) AS total_loss
   FROM testdb.oee_daily_summary t1
   JOIN testdb.oee_downtime_events t2 ON t1.machine_id = t2.machine_id
   WHERE t1.report_date >= '2026-06-01'
   GROUP BY t1.machine_id, t1.oee, t2.loss_category
   ORDER BY total_loss DESC
   """
   conn = get_connection()
   try:
       with conn.cursor() as cur:
           cur.execute(sql)
           cols = [d[0] for d in cur.description]
           rows = cur.fetchall()
       with open("../data/dynamic_out.csv", "w", encoding="utf-8", newline="") as f:
           w = csv.writer(f)
           w.writerow(cols)
           w.writerows(rows)
       print(f"导出 {len(rows)} 行到 ../data/dynamic_out.csv")
   finally:
       conn.close()
   ```

4. 用 `run_in_terminal` 执行，检查输出并根据错误迭代修正。
5. 对写/删操作，生成脚本时务必保留确认逻辑，避免误操作。

### 步骤 8：返回结果

- 查询类：输出记录摘要（前 20 行预览）或导出的 CSV 路径。
- 元数据探查类：输出表/字段清单及说明。
- 写入/删除类：输出影响行数与操作结果。
- 匹配类：输出相关表名、字段名及匹配理由，便于用户确认后续查询方向。
- 出错时：读取错误信息排查后重试；连接问题检查 `mysql_client.py` 输出。

## 安全与注意事项

| 项目 | 说明 |
|------|------|
| 账户权限 | 读操作建议用只读账户；写/删操作需 INSERT/UPDATE/DELETE 权限 |
| 删除不可逆 | `delete_data.py` 与 `write_data.py exec` 均需 `--yes` 确认；DELETE 必须带 `--where` |
| SQL 注入防护 | 表名/字段名参数做了标识符校验（仅允许 `[a-zA-Z0-9_]`）；WHERE 等自由文本由调用方负责 |
| 事务 | 写/删操作默认关闭 autocommit，失败自动 ROLLBACK |
| 批量大小 | CSV 批量导入逐行 INSERT，大量数据建议用 `LOAD DATA INFILE` 或分批执行 |
| 连接超时 | 默认 connect_timeout=10s, read_timeout=30s，长查询可能超时 |

## 不适用的场景

以下几种情况**不应使用本技能**，请用其他方式处理：

| 场景 | 原因 | 替代方案 |
|------|------|----------|
| DDL 操作（CREATE/ALTER/DROP TABLE） | 脚本仅支持 DML（增删查改） | 手动执行或用 `mysql` CLI |
| 大量数据导出（百万行级） | SELECT 全量拉取可能超时/OOM | 用 `mysqldump` 或分页导出 |
| 跨库 JOIN（不同 MySQL 实例） | 脚本连单一实例 | 用 FDI 或 ETL 工具 |
| 权限/用户管理（GRANT/CREATE USER） | 非数据操作范畴 | 用 `mysql` CLI |
| 存储过程/函数/触发器创建 | 超出数据操作范围 | 手动执行 |
| 已有项目封装好的复杂分析流程 | 可能已有专用工具 | 优先用项目已有的分析工具（如 capacity-analysis） |
| 数据迁移/同步 | 需要专门工具 | 用 DataX/Canal/DTS 等 |

## 典型使用流程示例

**场景：用户问"帮我分析最近一周各设备的 OEE 趋势"**

```bash
# 1. 先探查相关表和字段
python3 skills/mysql-skill/scripts/match_tables.py \
    --db testdb --question "最近一周各设备 OEE 趋势"

# 输出示例：
# { "tables": [
#   {"table":"oee_daily_summary", "fields":["machine_id","report_date","oee",...], "reason":"每日OEE汇总"},
#   {"table":"oee_machine_config", "fields":["machine_id","machine_name",...], "reason":"设备配置信息"}
# ] }

# 2. 确认表结构
python3 skills/mysql-skill/scripts/manage_db.py describe \
    --db testdb --table oee_daily_summary --json

# 3. 查询数据
python3 skills/mysql-skill/scripts/query_data.py filter \
    --db testdb --table oee_daily_summary \
    --fields "machine_id,report_date,oee,availability,performance,quality" \
    --where "report_date >= DATE_SUB(CURDATE(), INTERVAL 7 DAY)" \
    --order "report_date DESC" --limit 100 --json
```
