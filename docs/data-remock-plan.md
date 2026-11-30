# 业务化重灌数据方案（data re-mock）

> 目标：把 `HSMES_FengMei_SH_MP` 里原来「每表 1,000/10,000 行均匀随机」的样本数据，
> 换成一份**能对得上业务口径**的整线数据：一条电池包装配线、3 个产品、
> 4 个工位（`C0200A`/`C0700A`/`C1100A`/`P0170A`）、21 道工序、
> 过去 62 天的连续生产记录，共约 **140 万行**。
> 只做 `INSERT`，不动任何 DDL；清空由独立工具负责。

---

## 1. 链路总览

```mermaid
flowchart LR
    A[conf/mock_line_config.json<br/>产品/工位/工序/日历] --> B[line_model.py<br/>配置校验 → 强类型对象]
    A2[conf/mock_defect_codes.json<br/>conf/mock_downtime_causes.json] --> B
    B --> C[line_planner.py<br/>节拍+停机+质量仿真]
    C --> D[line_rows.py<br/>计划 → 92 张表行]
    D --> E[line_mock.py<br/>INSERT 脚本 + sqlcmd]
    E --> F[(SQL Server<br/>HSMES_FengMei_SH_MP)]
    F --> G[verify_line_dataset.py<br/>14 项业务断言]
```

| 阶段 | 输入 | 输出 | 是否连库 |
| --- | --- | --- | --- |
| 配置加载 | 3 个 `conf/*.json` | `LineConfig` | 否 |
| 排产仿真 | `LineConfig` + `as_of` + `seed` | `LinePlan`（整包旅程、停机、呼叫） | 否 |
| 行生成 | `LinePlan` + 数据字典 | `{表名: [行]}` | 否 |
| 脚本生成 | 行 + 列定义 | `*.sql`（INSERT，逐表分批） | 否 |
| 灌库 | `*.sql` | 数据库里的行 | 是 |
| 校验 | 数据库 | PASS/FAIL 清单 | 是 |

前四步完全离线、可复现：同一 `as_of` + `seed` 出来的脚本逐字节一致。

---

## 2. 文件清单

| 文件 | 作用 |
| --- | --- |
| `conf/mock_line_config.json` | 线体主数据：产品、路线、工位、工序、节拍、可靠性、质量、物料、人员、日历 |
| `conf/mock_defect_codes.json` | 48 个不良代码（8 组）+ 严重度 + 处置方式 |
| `conf/mock_downtime_causes.json` | 24 个停机原因（7 组）+ MTTR + 权重 + 责任方 |
| `tools/line_model.py` | 配置 → 不可变数据类；日历/班次/工位节拍计算 |
| `tools/line_planner.py` | 纯函数仿真：整包旅程、工位预约、停机事件、安灯呼叫 |
| `tools/line_rows.py` | 计划 → 92 张表的行，含主键分片、类型强制、枚举映射 |
| `tools/line_mock.py` | CLI：生成脚本、清空、灌库、`--top-up` 补数 |
| `tools/reset_mssql_data.py` | 只清数据（TRUNCATE/DELETE），库名白名单 + `--confirm` |
| `tools/verify_line_dataset.py` | 14 项业务体检 |
| `tests/test_line_model.py` | 19 项配置/日历断言 |
| `tests/test_line_planner.py` | 21 项仿真断言 |
| `tests/test_line_rows.py` | 23 项行级断言 |
| `tests/test_line_mock_sql.py` | 13 项 SQL 字面量/白名单断言 |

---

## 3. 业务底座

### 3.1 线体与产品

| 项 | 值 |
| --- | --- |
| 线体 | `LINE-PACK-01` 电池包装配线（上海工厂） |
| 节拍 | 720 s（瓶颈工位 `P0170A` 单件 700 s，利用率 ≈ 97%） |
| 工位 | `C0200A` 上料合拼 / `C0700A` 涂胶焊接 / `C1100A` 装配拧紧 / `P0170A` 测试下线 |
| 工序 | 21 道主工序 + 38 个工步（`StepLevel=1`） |
| 产品 | `F51`(45%, 4 模组/48 电芯) `F64`(35%, 5/60) `C64`(20%, 6/72) |
| 路线 | `RT-01` 乘用车（F51/F64）、`RT-02` 商用车（C64） |

### 3.2 日历

* 生产日 08:00 → 次日 08:00，A 白班 / B 夜班各 12 h；
* 正常日可用 **1,290 min**（4 段作业 + 4 次休息）→ 理论 107 包，日计划 95 包；
* 每周日只开 4 h（19 包）；每月 25 日盘点日只开白班 630 min（52 包）；
* 法定假日 10-01～10-03 只开 495 min；
* 每 3 天一次 35 min 换型。

> 日计划 95 包 < 理论产能 107 包，是为了让仿真里的停机/返修有地方消化，
> 避免「计划本身超出产能」这种一眼假的数据。

### 3.3 可靠性 / 质量

| 维度 | 设定 |
| --- | --- |
| MTBF | 360 min 起步，10 天内爬坡到 780 min（新线磨合） |
| MTTR | 6～40 min，按停机原因的权重抽 |
| 短停 | 5% 概率的 1～3 min 微停 |
| 停电 | 每周 0.6 次，全工位 12～40 min |
| 工序不良率 | 0.9%～3.0%（21 道工序合计 18.27%/包） |
| 不良处置 | 40% 报废 / 35% 返修 / 85% 复测 / 返修成功率 74%，最多 2 次 |
| 来料异常 | 第 38 天某批次电芯 ×3.0 倍不良（用于异常分析演示） |

---

## 4. 行落点（92 张表怎么来的）

| 表族 | 代表表 | 业务来源 | 62 天量级 |
| --- | --- | --- | --- |
| 主数据 | `Basic_DataDictionary` `Factory_Product` `Pack_Route*` | 配置里的工位/工序/不良/停机/物料全量落表 | 数百行 |
| 整包主表 | `Pack_BatteryPackInfo` | 一个整包一行，状态随仿真结局 | ~5,000 |
| 工序履历 | `Pack_RouteProcessLifeCycle` | 每个 PID 工序一行 + 每个工步一行 | ~21 万 |
| 过站 | `Pack_StationCrossInfo` `LOG_StationCrossPushLog` | 每个整包每工位一次进出 | 各 ~4 万 |
| 过程数据 | `Pack_Welding` `Pack_BatteryScrew` `Pack_GlueData` `Pack_Test*` | 按工序配置的 `table_counts` 展开（焊点 8、螺栓 8、模组 N） | 各 2～4 万 |
| 电芯/模组 | `Module_ModuleInfo` `Module_CellIncomingData` `Module_CellOcvTestData` | 每模组 N 电芯，含 OCV/IR/容量 | ~9 万 + 2×23 万 |
| 物料 | `Pack_BatteryMaterial` `Pack_BatteryMaterialBatch` | 每包 8 类物料 + 批次 | ~4 万 |
| 设备 | `Pack_EquipmentStatus` `Pack_EquipmentAlarmLog` | 每 6 h 快照 + 每次停机一条报警 | ~9 千 |
| 单据 | `Factory_WorkOrder` `Print_Job` `Print_JobReceipt` `Factory_BhTraceLog` | 每天一张工单、每包一张打印任务 | 数千 |
| 推送 | `LOG_ProcessReportPushLog` `mes_upload_log_mes_log` `Module_Mes*` | 每包/每天一条 | 数千 |

枚举契约（与 `services/` 里的读路径保持一致）：

* `Pack_RouteProcessLifeCycle.Status` 1 进行中 / 2 已完成；`Result` 1 OK 2 NG 3 跳过 4 超时；
  进行中的工序 `Result`/`EndTime` 为 `NULL`、`CycleSeconds = 0`，实时看板的
  `Status=2 AND Result<>3` 过滤会自然排除它们。
* 测试表 `TestResult` 用 `OK`/`NG` 文本，落在 `NG_VERDICTS` 里才算不良。
* `Pack_EquipmentStatus.EquipmentStatus` **等于** `EquipmentCode`（不是状态枚举），
  停机状态通过 `OnlineMode = 0` 表达 —— 这是 `live_service` 的既有契约。

---

## 5. 主键分片（`--top-up` 的基础）

```
Id = day_serial(生产日) × 10,000,000 + 表序号 × 20,000 + 当日序号
```

* 表序号取自数据字典的列序，`line_rows.table_bases()` 与 `line_mock.keep_days()` 共用同一份；
* 每天每表最多 2 万条，92 表合计 < 1,000 万，不会跨天串号；
* 因此「重灌某几天」= `DELETE ... WHERE Id BETWEEN lo AND hi`，
  只影响这几天，其余历史一行不动，可重复执行。

`--top-up` 会重新仿真到「现在」，只保留最近 N 天（按 ID 分区过滤）的行，
先删后插。

分片列由 `line_mock.shard_column()` 统一决定，**删与插必须同源**：

| 表的类型 | 张数 | 分片列 |
| --- | --- | --- |
| 有声明主键 | 64 | 主键（`Id` 等） |
| 无主键但有 `id` 列 | 27 | `Id` / `id`（`RowBuilder` 用同一个 `IdAllocator` 补号） |
| 两者都没有（`Print_MigrationHistory`） | 1 | 不参与 top-up，库里原样保留 |

### 写库的四个坑（都踩过）

| 坑 | 现象 | 处理 |
| --- | --- | --- |
| 有 `id` 列但没有主键 | `Print_*` `Module_*` `Factory_*` 整表写 0，`template_id` 关联断掉 | `RowBuilder.row()` 在无主键但存在 `id` 列时按 `IdAllocator` 补号，并按字典真实大小写回写 |
| top-up 只按主键删 | 27 张 pk-less 表「一行没删、整窗重插」，行数从 140 万涨到 225 万 | 抽成 `shard_column()`，`keep_days()` 与 `purge_days()` 共用；单测锁定两张名单一致（91 张） |
| `varbinary` 列 | `Print_LabelAsset.content` 塞字符串报 `Msg 257` | `_coerce()` 转 `bytes`，`_literal()` 输出 `0x…` |
| 列名写错 | 不报错，值被静默丢掉，落库全是默认值 | `RowBuilder.unknown_columns` 记账，`--emit-sql` 打印「列名检查 ✅」，单测卡死 |

---

## 6. 灌库策略

| 关注点 | 做法 |
| --- | --- |
| 清空 | `tools/reset_mssql_data.py`：92 张表逐表 `TRUNCATE`（失败回退 `DELETE`），前后各数一遍行数，最后 `DBCC CHECKDB` |
| 事务日志 | 灌库期间 `ALTER DATABASE ... SET RECOVERY SIMPLE`，结束后恢复原来的 `FULL`（实测日志不炸） |
| 批次 | 每条 `INSERT` ≤ 500 行（宽表自动降到 50 行/条），单条语句 < 8 万字符 |
| 失败处理 | `SET XACT_ABORT ON` + `sqlcmd -b`，任一语句报错立刻停 |
| 统计信息 | 灌完对 10 张热表 `UPDATE STATISTICS ... WITH FULLSCAN` |
| 服务器端列 | `timestamp/rowversion`（`SYS_ApplicationRelease.RowVersion`）与 identity 列自动排除 |

实测（62 天窗口）：

| 指标 | 值 |
| --- | --- |
| 生成耗时 | ~45 s（含仿真） |
| 脚本大小 | ~450 MB |
| 行数 | 1,402,802 行（92 张表） |
| 灌库耗时 | 570 s（约 9.5 min） |
| 峰值内存 | ~2 GB |

---

## 7. 时钟对齐（**踩过的坑**）

SQL Server 容器是 `Etc/UTC`，宿主机是 `CST (+8)`，两者相差 8 小时。
`dashboard_service` 直接用 `GETDATE()` 做窗口，`live_service` 用
`SELECT GETDATE() AS DbNow` 做锚点 —— **都按库内时钟算**。

所以 `line_mock --as-of` 默认取 `db`（即 `SELECT GETDATE()`），
不要把宿主机时间灌进去，否则会得到「未来 8 小时」的数据，
实时看板会算出自相矛盾的滞留时长。

---

## 8. 校验（`tools/verify_line_dataset.py`）

| # | 断言 | 说明 |
| --- | --- | --- |
| 1 | 结构未变 | 92 表 / 1,869 列 / 64 主键，与字典完全一致 |
| 2 | 无空表 | 92 张表都有行 |
| 3 | ID 唯一 | 表有主键就查主键，没有就查 `Id`/`id`：`COUNT(*) = COUNT(DISTINCT ID)`（91 张） |
| 4 | 跨表闭环 | 工序/过站/物料/模组/电芯都能找到父记录 |
| 5 | 时间单调 | 同一整包的工序 `StartTime` 不早于上一步 `EndTime`（容差 60 s） |
| 6 | `CycleSeconds` 自洽 | 与 `DATEDIFF(SECOND, StartTime, EndTime)` 偏差 ≤ 1 秒 |
| 7 | 状态分布 | 完成 85%～99.5%、报废 0.2%～8% |
| 8 | 测试不良率 | 6 张测试表各 0.1%～15%；`Pack_BoxAirFirstCheck` 是首检确认（`ng_rate=0.0`），全 OK 属预期，不参与统计 |
| 9 | 编码可追溯 | 工位/工序/报警/物料编码都能在 `Basic_DataDictionary` 找到 |
| 10 | 停机充足 | 报警与离线快照各 ≥ 100 条 |
| 11 | 数值量程 | 扭矩 2～12 N·m、涂胶 0.3～8 g、焊缝 1.0～1.5 mm、压力 800～2,600 N |
| 12 | 数据新鲜度 | `MAX(EndTime)` 距 `GETDATE()` ≤ 90 min（= 最长班次停歇 45 min + 一次重灌 10 min + 余量；实时看板判 stale 的阈值仍是 15 min，要班中也新鲜就灌完再跑 `--top-up --hours 2`，44 s） |
| 13 | 数据量级 | 80 万～300 万行 |
| 14 | 库健康 | `DBCC CHECKDB ... WITH NO_INFOMSGS` 无输出 |

---

## 9. 缺口清单（这份数据表达不了的）

1. **高频时序测点**：现场约 60 个秒级 tag（电流/电压/温度/伺服曲线）没有对应的关系表列，
   `Pack_ProcessDataCollection` 只放了抽样的 json 明细。真实的这类数据应在
   TDengine/InfluxDB，本方案不在 SQL Server 里硬造。
2. **电芯级明细的规模**：一条线满产一年多就是亿级电芯记录。本次按 62 天全量落
   `Module_CellIncomingData` / `Module_CellOcvTestData`（各 ~23 万行）；
   若要演示「一年以上」，需要 `--cell-scale 0.2` 抽样或分表。
3. **休息/停机造成的空档**：看板的 gap 指标会看到 4 次/天的计划休息空档
   （5～45 min），属于真实排班，不是数据缺失。
4. **多线多厂**：目前只有一条线一个工厂。`SYS_OU`/`Factory_*` 已经按多组织建了结构，
   扩线只需再加一份 `mock_line_config.json`。
5. **MES 上行回执**：`mes_upload_log_mes_log` 只造了成功回执，没有造对方系统超时重试的失败链路。

---

## 10. 操作手册

```bash
# 0) 只看仿真结果（不连库）
python -m tools.line_mock --plan-only

# 1) 只生成脚本，先掂量一下体积
python -m tools.line_mock --emit-sql --script tmp/line_seed.sql

# 2) 清空 + 灌库（会连库，建议先停后端）
python -m tools.line_mock --reset --execute

# 3) 补最近 6 小时（Id 分区替换，可重复执行）
python -m tools.line_mock --top-up --hours 6 --execute

# 4) 体检
python -m tools.verify_line_dataset

# 5) 补上质量页的规格限 + 能力快照（**后端需已启动**）
python tools/seed_spec_limits.py

# 6) 只看行数
python -m tools.reset_mssql_data --check --top 20
```

第 5 步不能省：重灌只负责业务数据，`conf/spec_limits.json` 这个账本是独立文件。
账本空着时 `/api/v1/quality/*` 会静默返回 0 条规格 / 0% 覆盖率 / 空能力看板，
页面不报错、只是没数。`seed_spec_limits.py` 走 `PUT
/api/v1/quality/specifications/{table}/{column}` 让服务端自己记账本与变更历史，
再逐条 `POST /api/v1/quality/capability` 写快照；幂等，可反复跑。
当前口径：14 条关键特性（拧紧扭矩/角度、涂胶宽度/胶量/胶比、焊缝熔深/焊速/
功率/气压、OCV、极柱偏差、等离子功率、水洗线速与喷距），`Cpk 1.09~1.76`，
覆盖 14/115 个数值列。注意只配**数值列**：`Pack_BlockIntoBoxData` 的
`BBlockForce/BBlockStroke/InBoxSpeed` 在源库是 `varchar`，配了也不进覆盖率。

回滚：灌库前的备份在容器内 `/var/opt/mssql/data/pre_remock.bak`，
需要时 `RESTORE DATABASE ... WITH REPLACE` 即可。

```bash
docker exec mssql-linux sh -lc \
  'export SQLCMDPASSWORD="$MSSQL_SA_PASSWORD"; \
   /opt/mssql-tools18/bin/sqlcmd -S localhost -U sa -C -b -Q \
   "RESTORE DATABASE [HSMES_FengMei_SH_MP] FROM DISK=N'"'"'/var/opt/mssql/data/pre_remock.bak'"'"' WITH REPLACE;"'
```
