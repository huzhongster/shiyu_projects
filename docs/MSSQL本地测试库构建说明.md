# MSSQL 本地测试库构建说明

> 目标：在本地已有的 SQL Server 2022 容器里，按 ToolsNet 现场库的**真实表结构**建库建表，
> 并按**受控的数据规模**灌入测试数据，供 ETL / 图谱导入 / 健康度评分等后续开发直接使用。
>
> 结构来源：`docs/survey_out/survey_raw.json`（现场库结构勘查结果）+ `docs/survey_out/samples/*.csv`（每表样本数据）。

---

## 1 环境

| 项目 | 值 |
|---|---|
| 容器名 | `mssql-linux`（已存在，**不新建**） |
| 镜像 | `mcr.microsoft.com/mssql/server:2022-latest` |
| 版本 | SQL Server 2022 RTM-CU28 `16.0.4325.4` Developer Edition（Linux / Ubuntu 22.04） |
| 端口 | `0.0.0.0:1433 -> 1433` |
| 重启策略 | `unless-stopped` |
| 登录 | `sa` / 见容器环境变量 `MSSQL_SA_PASSWORD`（脚本从容器 Env 读取，避免明文落盘） |
| 目标库 | `AtlasCopco_ToolsNet_Database` |
| 排序规则 | `SQL_Latin1_General_CP1_CI_AS` |
| 兼容级别 | `150`（对齐现场 SQL Server 2019） |
| 恢复模式 | `SIMPLE` |

连接串（SSMS / DBeaver / pyodbc）：

```
Server=172.22.186.240,1433      # 或 localhost / 宿主机 IP
Authentication=SQL Server Authentication
User Name=sa
Password=<见容器环境变量 MSSQL_SA_PASSWORD>
Database=AtlasCopco_ToolsNet_Database
Trust Server Certificate=True
```

> `AtlasTN8Report` / `Atlas@12345` 是**现场**报表库账号，本地实例里不存在，
> 本流程统一用 `sa`。若后续应用要用该账号，可在本地库上补建登录与映射（见 §7）。

---

## 2 数据规模策略

现场库共 **265 张业务表**、约 **6.13 亿行**。本地不追求 1:1，按"能验证功能、能被开发接受"的原则压缩：

| 现场行数 `row_count` | 本地处理 |
|---|---|
| `= 0` | 只建表，不插数据 |
| `> 100 000` | 插 **100,000** 行（取样本中 `__row_no` 最大的若干条做模板，即"最新"数据） |
| `<= 100 000` | 全量插入 |

结果（见 `out/mssql_ddl/ddl_report.md`）：

| 指标 | 现场 | 本地 |
|---|---:|---:|
| 表数 | 265 | 265 |
| 总行数 | 612,921,529 | **2,709,740** |
| 有数据表 | — | 113 |
| 空表 | — | 152 |
| 被截断表（>10 万） | — | 23 |
| 外键 | 278 | 278 |

行数分布：0 行 152 张；>1000 万 17 张；100 万–1000 万 3 张；10 万–100 万 3 张；≤10 万 90 张。

### 2.1 样本数据的两个坑

1. `samples` 里的 `image`（二进制）列在勘查时被截断，值形如 `0x1F8B0800...(4075 bytes)`。
   **不能原样入库**，灌数脚本对带截断标记的值统一写入 gzip 魔数头 `1F8B0800000000000003`（8 字节 BLOB），
   保证 `IS NOT NULL` 与非空判断可用，但不承诺可解压。
2. 部分 10 万行以下的小表样本是**等距抽样**（CSV 行数 < 现场行数），不能当作全量数据。
   灌数脚本因此不假设样本行数 = 目标行数，见 §2.2。

### 2.2 主键预分配 + 外键查表（关键设计）

这是保证"外键一定 join 得上、`WITH CHECK` 一定通过"的核心：

- 每张表的目标行数 `N = 0 if row_count==0 else min(row_count, 100000)`。
- **主键**：
  - 若样本行数 ≥ N（真·小表）→ 直接用**真实主键值**；
  - 否则（被截断/被抽样）→ 由 `(表名, 行号)` **确定性合成**：
    整型 `i+1`、GUID 用 `uuid5`、字符串 `前缀+序号`、时间 `基准+i 秒`；
    复合主键按**混合进制展开**（池最大的列变化最快），保证组合唯一。
- **外键列不入样本值**，而是从父表已分配的主键池里按行号确定性取（`(i*0x9E3779B1) ^ hash(FK名)`）。
  因此子表值必然存在于父表。
- 主键列若同时是外键（1:1 表，如 `ResultTightening.ResultID`）→ 直接复用父表主键池，天然 1:1。
- 6 个引用**非主键唯一列**的外键（如 `ResultValueInteger -> ResultValueIntegerLookup(string)`）→
  从**父表库里已存在的真实取值**执行 `SELECT DISTINCT` 构成专用键池（父表都是很小的查找表），
  灌数时若连接可用就走这条路；不可用时才退回从父表模板重建。
- **复合外键按组取值**：同一外键的多列必须来自父表的**同一行**（`tup[0], tup[1]`），
  且处理顺序为"列数多的组优先"——像 `ResultValueInteger.ResultValueTypeID` 这种既属于
  复合外键又属于单列外键的列，一旦被复合组占用就不再被单列组覆盖，否则会产生 9.8 万孤儿行。
- 空父表 + 可空外键列 → 写 `NULL`（已核对：82 处指向空父表的非空外键**全部位于 0 行子表**，无真实冲突）。
- **外键统一在数据灌完之后**以 `ALTER TABLE ... WITH CHECK ADD CONSTRAINT` 创建，
  因此**插入顺序、循环引用都无需考虑**。
- 3 处外键引用了父表**非主键列**，`04_post_load.sql` 会先在父表上 `DELETE` 重复行、
  再补 `UQ_*` UNIQUE 约束，才有资格被引用（实测 `ResultValueIntegerLookup` 有 1 组重复）。
- `04_post_load.sql` 全部语句**幂等**（`IF NOT EXISTS` 判重时带 schema），可反复执行；
  同名外键出现在 `ACDC`/`TNDC_Legacy`/`ToolsNet` 三个 schema 下是正常的（SQL Server 约束名只在 schema 内唯一）。

---

## 3 产物

### 3.1 生成器脚本

| 脚本 | 作用 | 运行位置 |
|---|---|---|
| `tools/mssql_ddl_gen.py` | 离线：`survey_raw.json` → DDL + `manifest.json` | 宿主机 |
| `tools/mssql_seed.py` | 连库：执行 DDL、灌数据、建外键、核对 | 容器内（pyodbc） |

### 3.2 `out/mssql_ddl/`（由 `mssql_ddl_gen.py` 生成）

| 文件 | 内容 |
|---|---|
| `00_create_database.sql` | `DROP DATABASE IF EXISTS` + `CREATE DATABASE` + 兼容级别/恢复模式 |
| `01_schemas.sql` | 建 schema（`ACDC` / `TNDC_Legacy` / `ToolsNet` / `dbo` …） |
| `02_tables.sql` | 265 张表的 `CREATE TABLE`（含 `IDENTITY`、`NOT NULL`、长度/精度） |
| `03_primary_keys.sql` | 265 个主键（GUID 主键用 `NONCLUSTERED`，其余 `CLUSTERED`） |
| `04_post_load.sql` | `DBCC CHECKIDENT RESEED` + 3 个 `UQ_*` 唯一约束（含去重）+ 278 个外键 `WITH CHECK` + `sp_updatestats`（幂等）|
| `05_verify.sql` | 验收查询（表数 / 外键可信数 / Top 25 行数 / 空表数） |
| `ddl_report.md` | 规模对照与截断表清单 |
| `manifest.json` | 每表的目标行数、列定义、主键、外键、样本 CSV 路径（灌数脚本的唯一输入） |

### 3.3 容器内工作目录 `/tmp/jac_seed/`

```
/tmp/jac_seed/
├── ddl/            # 上面 00~05 + manifest.json
├── samples/        # 266 个样本 CSV
└── mssql_seed.py
```

---

## 4 一键重建（容器内）

```bash
cd /root/projects/jac_tuzhuang_project

# 1) 宿主机：重新生成 DDL + manifest（结构有变化时才需要）
python tools/mssql_ddl_gen.py

# 2) 取 sa 密码（不打印）
export MSSQL_PASSWORD=$(docker inspect mssql-linux \
  --format '{{range .Config.Env}}{{println .}}{{end}}' \
  | sed -n 's/^MSSQL_SA_PASSWORD=//p')

# 3) 把产物同步进容器
docker exec mssql-linux bash -c 'mkdir -p /tmp/jac_seed'
docker cp tools/mssql_seed.py            mssql-linux:/tmp/jac_seed/
docker cp out/mssql_ddl                  mssql-linux:/tmp/jac_seed/ddl
docker cp docs/survey_out/samples        mssql-linux:/tmp/jac_seed/samples

# 4) 建库 + 建表 + 灌数 + 建外键 + 核对（DROP 同名库，约 35 分钟）
docker exec -u root -e MSSQL_PASSWORD="$MSSQL_PASSWORD" mssql-linux \
  bash -lc 'cd /tmp/jac_seed && python3 mssql_seed.py \
    --manifest ddl/manifest.json --ddl-dir ddl \
    --samples-dir /tmp/jac_seed/samples --init --yes'
```

### 4.1 常用参数

```bash
python3 mssql_seed.py --dry-run                 # 不连库，打印计划与样例数据
python3 mssql_seed.py --verify-only             # 只核对行数/外键
python3 mssql_seed.py --resume --yes            # 断点续灌：已达目标行数的表直接跳过
python3 mssql_seed.py --only '^ACDC\.Result' --truncate --yes
python3 mssql_seed.py --skip '^TNDC_Legacy\.' --truncate --yes
python3 mssql_seed.py --no-post-load            # 灌数但不建外键
python3 mssql_seed.py --batch 10000 --cap 200000
```

`--init` / `--truncate` 是破坏性操作，必须显式加 `--yes`。

`pyodbc` 的 `fast_executemany` 会按 `SQLDescribeParam` 返回的列宽预分配参数缓冲区，
而 `image` / `text` / `varbinary(max)` 的宽度是 2GB，���接就 `MemoryError`。
脚本对含这类列的表自动调用 `setinputsizes()` 显式声明 8000 字节宽度；
万一仍报内存不足，会自动降级为逐行插入（速度慢但能跑完）。

---

## 5 分步执行（不想一键跑时）

```bash
D=/tmp/jac_seed/ddl
SQLCMD="/opt/mssql-tools18/bin/sqlcmd -S localhost -U sa -C -b"
export SQLCMDPASSWORD="$MSSQL_PASSWORD"

# 结构
for f in 00_create_database.sql 01_schemas.sql 02_tables.sql 03_primary_keys.sql; do
  $SQLCMD -i "$D/$f" || break
done

# 数据（--init 已跳过，表已存在）
docker exec -u root -e MSSQL_PASSWORD="$MSSQL_PASSWORD" mssql-linux \
  bash -lc 'cd /tmp/jac_seed && python3 mssql_seed.py \
    --manifest ddl/manifest.json --ddl-dir ddl \
    --samples-dir /tmp/jac_seed/samples --no-post-load --yes'

# 外键 + 统计信息
$SQLCMD -i "$D/04_post_load.sql"

# 验收
$SQLCMD -i "$D/05_verify.sql"
```

---

## 6 验收

`05_verify.sql` / `--verify-only` 会检查：

1. `sys.tables` 业务表数 = **265**；
2. `sys.foreign_keys` = **278**，且 `is_not_trusted = 1` 的数量 = **0**（说明全部用了 `WITH CHECK`）；
3. 各表 `COUNT_BIG(*)` 与 `manifest.json` 的 `target_rows` 一致（截断表 = 100,000）；
4. 总行数 ≈ **2,709,740**（唯一键去重会删掉极少量完全重复的查找表行，实测 **2,709,739**）；空表 **152** 张；
5. `sys.identity_columns` 的 `last_value` 不小于实际最大值（`RESEED` 生效）。

手工抽查：

```sql
SELECT TOP 5 * FROM [ACDC].[Result];
SELECT COUNT(*) FROM [ACDC].[ResultToGraph];
-- 外键连通性抽查
SELECT COUNT(*) FROM [ACDC].[Result] r
JOIN [ACDC].[ResultToGraph] rg ON rg.[ResultID] = r.[ID];
```

---

## 7 附：给应用建现场报表账号（可选）

```sql
USE [master];
IF NOT EXISTS (SELECT 1 FROM sys.server_principals WHERE name = 'AtlasTN8Report')
    CREATE LOGIN [AtlasTN8Report] WITH PASSWORD = 'Atlas@12345', CHECK_POLICY = OFF;
GO
USE [AtlasCopco_ToolsNet_Database];
IF NOT EXISTS (SELECT 1 FROM sys.database_principals WHERE name = 'AtlasTN8Report')
    CREATE USER [AtlasTN8Report] FOR LOGIN [AtlasTN8Report];
GO
ALTER ROLE [db_datareader] ADD MEMBER [AtlasTN8Report];
ALTER ROLE [db_datawriter] ADD MEMBER [AtlasTN8Report];
GO
```

---

## 8 已知限制

- 数据是**合成/抽样轮转**的，列间业务相关性（如同一 Result 下的 Graph 与 Tightening 真值一致性）不保证；
  只保证**键完整性与类型合法性**。
- `image` 列为 8 字节占位 BLOB，不可解压。
- 未创建现场库上的**非主键索引、触发器、视图、存储过程、默认值约束**——
  只迁移了表 + 主键 + 外键 + 3 个必需的 `UQ_*` 唯一约束。若后续需要，可再补一轮索引勘查。
- 复合主键的合成值用"与组合空间互素的步长做置换"，保证唯一性的同时避免小基数位列在前 10 万行里
  几乎不变（如 `EventToEventExtraInformation.ExtraInformationTypeID`）造成的分布退化。
- 自增列在灌数期间用 `SET IDENTITY_INSERT ON`，灌完 `DBCC CHECKIDENT ... RESEED` 对齐。
- 灌数是**单连接串行**的，容器内稳定在 **1,300 行/秒**左右（占满 100,000 行约 77 秒/张表），
  全量 271 万行约 **35 分钟**。想更快可以按表拆成多个 `--only` 并行跑（外键在最后统一建，互不阻塞）。
- 容器 `mssql-linux` 未做数据卷外挂持久化校验，**删除/重建容器会丢库**；重要的话建议 `docker commit` 或额外挂卷。

---

## 9 当前状态（2026-12 已完成）

`mssql-linux`（`mcr.microsoft.com/mssql/server:2022-latest`，`0.0.0.0:1433`）上的
`AtlasCopco_ToolsNet_Database` 已建好并灌满：

| 项目 | 结果 |
|---|---|
| 业务表 | **265**（`ACDC` / `TNDC_Legacy` / `ToolsNet`） |
| 主键 | 265 个，全部创建 |
| 外键 | **278** 个，`is_not_trusted = 0`、`is_disabled = 0` |
| 唯一的非主键约束 | 3 个 `UQ_*`（供 3 个复合外键引用） |
| 总行数 | **2,709,739**（目标 2,709,740，差 1 行为唯一键去重删除） |
| 空表 | 152 张（源库本来就 0 行） |
| 统计信息 | `sp_updatestats` 已执行 |

验证：`sqlcmd -i /tmp/jac_seed/ddl/05_verify.sql` 输出 `fk_total = 278`、`fk_untrusted = 0`、
`empty_tables = 152`。

后续如要重建，按第 4 节 `--init --yes` 全量跑一遍即可（约 35 分钟）。
