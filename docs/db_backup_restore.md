# 数据库备份 / 还原（`tools/dump_db.py`）

把 SQL Server 上的 MES 库整库（结构 + 数据）导出成**纯文本 `.sql`**，再导入到任意
新库名。不依赖 `sqlcmd`、不依赖 `BACKUP DATABASE`（无需磁盘共享权限），
也不读 `config/db_config.json` —— 连接参数**硬编码在脚本顶部的 `SOURCE` 常量里**。

## 1. 为什么不用 `BACKUP DATABASE ... WITH COPY_ONLY`

| 方式 | 需要什么权限 | 文件落在哪 | 能否改库名导入 |
|---|---|---|---|
| `BACKUP DATABASE` | `db_backupoperator` + 目标机目录写权限 | **服务器本机磁盘**（要能访问到） | 不能，只能 `RESTORE ... WITH MOVE` 到同名/新名但同结构 |
| `dump_db.py` | 只读 `SELECT` + `sys.*` 元数据 | 跑脚本的机器（文本文件） | **可以**，文件里不含 `USE` / `CREATE DATABASE` |

生产库只给了 `read_user` 只读账号，且拿不到服务器文件系统，所以走文本导出。

## 2. 导出（dump）

```bash
# 全库：结构 + 数据 + 外键 + 视图，并附行数报表
python tools/dump_db.py dump --report

# 输出到指定文件
python tools/dump_db.py dump -o backups/hsmes_20261128.sql --report

# 只要结构
python tools/dump_db.py dump --no-data -o backups/schema_only.sql

# 只导部分表
python tools/dump_db.py dump --tables dbo.SYS_User,SYS_Role -o backups/user.sql
python tools/dump_db.py dump --like '%Pack%' -o backups/pack.sql

# 数据太大：每张表只取最新的 50 万行，更早的丢掉
python tools/dump_db.py dump --latest 500000 -o backups/recent.sql
```

默认输出 `backups/dump_<库名>_<时间戳>.sql`（`backups/` 已在 `.gitignore` 里）。

| 参数 | 说明 |
|---|---|
| `-o/--out` | 输出文件 |
| `--tables` | 逗号分隔，可写 `schema.table`，也可只写表名 |
| `--like` | 表名 `LIKE` 过滤 |
| `--no-data` | 只导结构 |
| `--include-views` | 附带视图定义（`CREATE VIEW`） |
| `--foreign-keys` | 附带外键，**统一放在所有数据之后**，规避插入顺序问题 |
| `--no-dirty-read` | 默认用 `READ UNCOMMITTED` 避免锁生产表；加此项改为默认隔离级别 |
| `--report` | 额外写 `<文件>.rows.txt` 行数报表 |
| `--latest 行数` | **每张表**只导最新的 N 行（默认 0 = 全导），详见下方「只导最新数据」 |
| `--sleep 秒` | 每张表导完后的间隔，**默认 2 秒**，0 = 不间隔（对生产库友好） |
| `--log 路径` | 日志文件，默认 `backups/logs/dump_<db>_<时间>.log` |
| `--no-log` | 不写日志文件，只打控制台 |
| `--host/--port/--user/--password/--database` | 临时覆盖硬编码源库 |

### 只导最新数据（`--latest`）

整库太大时，用 `--latest N` 让**每张表各自最多导 N 行**（按“哪张表超了就截哪张”，
小表/参照表不受影响，数据完整性最好）：

- **排序键优先级**：先找时间列，命中名字越可信的越优先（`ModifyTime` /
  `UpdateTime` > `CreateTime` > 任何以 `Time`/`Date` 结尾的日期类型列），
  按它 `DESC`；同一时间戳再按主键 `DESC` 定 tie-break。
- 没有时间列的表 → 按**主键降序**（你们的 PK 是自增 bigint，ID 越大越新）。
- 既无时间列又无主键的表 → 无法判断新旧，整表全导并在日志里标注。
- 日志会逐表输出 `（只取最新 N 行）`，末尾汇总列出被截断的表名。

SQL 大致是 `SELECT TOP (N) 列清单 FROM 表 ORDER BY [ModifyTime] DESC, [ID] DESC`，
所以保留的是**尾部最新**的那些行，主键最大值与源库一致。

```text
[17:41:28]   [1/2] dbo.Factory_BhTraceLog      100 行  0.0s  （只取最新 100 行）
[17:41:28] dump 完成：2 张表 / 200 行 / 0.1 MB / 0.1s
[17:41:28] 其中 2 张表被截断为最新 100 行：dbo.Factory_BhTraceLog、dbo.LOG_OperationLog
```

注意：截断后父子表的引用可能不完整（本库无外键约束、默认不带 `--foreign-keys`
时不影响导入）；带 `--foreign-keys` 又截断了父表会报外键冲突。

### 生成文件的结构

```
/* 头部注释：源库、生成时间、表数、视图数、用法提示 */
SET NOCOUNT ON;
SET XACT_ABORT OFF;
GO
/* ============ 1. 建表 ============ */
CREATE TABLE [dbo].[xxx] ( ... );   -- 每张表一段，GO 分隔
/* ============ 2. 数据 ============ */
INSERT INTO [dbo].[xxx] (列清单) VALUES (...),(...);  -- 每 200 行一批
/* ============ 3. 视图 ============ */   -- 有 --include-views 时
/* ============ 4. 外键 ============ */   -- 有 --foreign-keys 时
PRINT 'dump 导入完成';
```

### 覆盖到的结构细节

- 列类型全带长度/精度/标度：`nvarchar(50)`、`nvarchar(max)`、`decimal(18,4)`、
  `datetime2(7)`、`float(53)`；用户自定义类型带 schema 前缀。
- `IDENTITY(seed,inc)`、`NOT NULL`、`COLLATE`（仅字符类型）。
- 具名 `DEFAULT` 约束保留原约束名；未命名的直接写 `DEFAULT`。
- 计算列 `AS (<表达式>)`，`PERSISTED` 保留。
- `PRIMARY KEY` / `UNIQUE` 约束：名称、列顺序、`ASC/DESC`、`CLUSTERED/NONCLUSTERED`。
- 外键：`--foreign-keys` 时在数据之后统一创建。
- **`timestamp` / `rowversion` 列写进建表语句，但从 INSERT 列清单和 SELECT 里排除**
  —— 这种列由服务器自动生成，显式插值会报
  `273 Cannot insert an explicit value into a timestamp column`。
- **计算列同样排除**在 INSERT 之外。

### 字面量格式

| 类型 | 输出 |
|---|---|
| `nvarchar/char/…` | `N'…'`（内部单引号翻倍） |
| `varbinary/binary/image` | `0x…` |
| `money/decimal/numeric/float` | 原样数字 |
| `uniqueidentifier` | `'…'` |
| `date/datetime/datetime2/time` | `'YYYY-MM-DDTHH:MM:SS.mmm'` |
| `NULL` | `NULL` |

时间格式固定 **3 位毫秒 + `T` 分隔**，因为 `datetime` 只接受 ≤3 位小数
（6/7 位会报 `241 Conversion failed`），而 `T` 分隔与 `DATEFORMAT` / 语言设置无关。
代价是 `datetime2(7)` 的第 7 位会丢（可接受）。

## 3. 导入（restore）

```bash
# 建库 + 导入
python tools/dump_db.py restore -i backups/hsmes.sql --target-db HSMES_COPY \
    --create-db --user sa --password '...'

# 库已存在，直接导入
python tools/dump_db.py restore -i backups/hsmes.sql --target-db HSMES_COPY \
    --user sa --password '...'

# 只检查文件可读性
python tools/dump_db.py restore -i backups/hsmes.sql --target-db X --dry-run

# 某批失败也继续（最后统一列失败明细）
python tools/dump_db.py restore -i backups/hsmes.sql --target-db X --continue-on-error
```

| 参数 | 说明 |
|---|---|
| `-i/--input` | dump 生成的 `.sql` |
| `--target-db` | 目标库名（可任意命名） |
| `--create-db` | 库不存在时先 `CREATE DATABASE`（需 `dbcreator`/`sysadmin`） |
| `--continue-on-error` | 失败继续，最后汇总明细 |
| `--dry-run` | 只解析文件 |
| `--timeout` | 单批超时（默认至少 600 s） |
| `--sleep 秒` | 每批执行后的间隔，默认 0（不间隔） |
| `--log 路径` | 日志文件，默认 `backups/logs/restore_<目标库>_<时间>.log` |
| `--no-log` | 不写日志文件，只打控制台 |
| `--host/--port/--user/--password` | 目标实例连接参数 |

导入过程按 `GO` 切批逐条执行，每 20 批打印一次进度；结束后打印
`成功批数 / 失败批数 / 耗时 / 驱动`，有失败则列出批次号 + 错误 + 语句前 200 字符。

### 中间过程日志

`dump` 和 `restore` 的每一行输出都带 `[YYYY-MM-DD HH:MM:SS]` 时间戳，**同时写
stderr 和日志文件**（默认 `backups/logs/`，可用 `--log` 改路径、`--no-log` 关掉）。

- dump 会记：源库 / 输出文件 / 表间隔 / 隔离级别 / 驱动 / 待导出对象数 /
  建表完成（含文件大小）/ **每张表的行数与耗时** / 大表每 5 万行的中间进度 /
  表间隔的等待 / 视图与外键数量 / 最终汇总。
- restore 会记：备份文件大小 / 目标实例 / 批间隔 / 驱动 / 每 20 批的进度
  （含批/s 与已失败数）/ 每一个失败批的错误与语句片段 / 最终汇总。

```text
[2026-11-28 16:59:11]   [1/3] dbo.Basic_CustomFormConfig                6 行     0.0s
[2026-11-28 16:59:11]         间隔 2.0s 后继续…
[2026-11-28 16:59:13]   [2/3] dbo.Basic_DataDictionary                  157 行     0.0s
```

### 生产库降压

`dump` 的 `--sleep` **默认 2 秒**（每张表导完停一下），就是为了不让备份把生产库
拉到高负载；不在乎时长时可 `--sleep 0` 关掉。92 张表满负荷下大约只多花 3 分钟。
`restore` 的 `--sleep` 默认 0（目标是自己的库，不需要减速）。

因为文件里不含 `USE`，导入的是 `--target-db` 指定的库；表都带 `[dbo].` 前缀，
所以建表语句一律落在 `dbo` 下（源库非 `dbo` 的 schema 会相应带前缀）。

## 4. 实测（本地 mock 库）

| 项目 | 结果 |
|---|---|
| 源库 | `HSMES_FengMei_SH_MP`，92 表，1,413,212 行 |
| 全量 dump | 510.9 MB / 53.4 s |
| 全量 restore | 7220 批，成功 7220 / 失败 0 / 573.2 s |
| 一致性校验 | `tools/verify_restore.py`：92 表、1,413,212 行，行数/列结构/主键全一致 ✅ |
| 抽样校验 | `SYS_Button`、`SYS_System`、`SYS_ApplicationRelease` 行内容与列元数据均一致；`PK_*` 约束重建成功 |

## 5. 已知限制

- **不导出**：存储过程 / 函数 / 触发器 / 索引（非 PK 的非聚集索引）/ 序列 /
  同义词 / 用户与权限 / 分区方案。需要这些请用 `BACKUP DATABASE` 或 SSDT。
- 大表按 200 行一批切分，单批字符串超 40 万字符会再拆，避免单条语句过长。
- 源端默认 `READ UNCOMMITTED`：导出的是**不一致快照**（边导边写可能撕裂）。
  要一致快照请在生产低峰期导出，或改用 `BACKUP DATABASE`。
- 导入不做事务包裹：中途失败会留下部分表，重导前建议先 `DROP DATABASE`。

## 6. 相关脚本

- `tools/verify_restore.py` —— 对比源库与还原库：表清单、逐表行数、列元数据、
  主键定义，输出差异清单与结论（可作为还原后必跑的一步）。
- `tools/list_prod_tables.py` —— 只列生产库表清单（表名 / 列数 / 估算行数），
  同样自包含硬编码连接参数。
