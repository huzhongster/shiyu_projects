# Atlas Copco ToolsNet 正式环境数据库技术文档

> **数据来源**：江淮汽车生产实例 `172.22.186.240:1433` / 库 `AtlasCopco_ToolsNet_Database`，以 `AtlasTN8Report` 账号只读调查，实测于 2026-12-10 14:55:44，全量调查耗时 51分38秒。
> **定位**：以**生产库实际结构为准**的数据字典，用于替代 `ToolsNet8.13_数据库表结构解析.md`（官方 8.13.0 文档转录版）。两者冲突时以本文件为准。

---

## 目录

- **0 阅读说明与调查方法**
- **1 实例与数据库概况**
- **2 数据库总览**
- **3 ACDC 采集库（174 张表）**
  - 3.1 结果主链（Result 族）
  - 3.2 结果扩展值（ResultValue / ResultStep 族）
  - 3.3 曲线族（Graph）
  - 3.4 程序与限值（Program / ProgramParameter / SPC）
  - 3.5 单元与控制器（Unit）
  - 3.6 工具与部件（Tool）
  - 3.7 事件与报警（Event）
  - 3.8 报表聚合与最新值（Reporting）
  - 3.9 装配控制扩展（Pc 系列，未启用）
  - 3.10 归档接口（Archive*）
  - 3.11 运维与迁移日志（Log 族）
  - 3.12 基础字典与配置
- **4 ToolsNet 应用库（59 张表）**
  - 4.1 用户、权限与个人化（ToolsNet 应用库）
  - 4.2 通知与推送（Notifying / PushMessage）
  - 4.3 SPC 系数与规则引擎
  - 4.4 运维与归档目标（ToolsNet 侧）
- **5 TNDC_Legacy 旧系统兼容层（32 张表）**
- **6 外键关系总表（281 条）**
- **7 与官方 8.13.0 文档的差异**
- **8 功能启用状态矩阵**
- **9 生产环境可直接执行的查询**
- **附录 A　265 张表总清单**
- **附录 B　判定状态字典**

---

## 0 阅读说明与调查方法

| 项目 | 内容 |
|---|---|
| 调查方式 | 直读 `sys.tables` / `sys.columns` / `sys.foreign_keys` / `sys.partitions`，逐表 `COUNT(*)` 校验 |
| 样例策略 | 按主键等间隔（stride=1000）抽 100 行，单表最多 5000 行；无主键表按物理顺序取前 100 行 |
| 表覆盖 | 265 张用户表（现场视图数为 0） |
| 列覆盖 | 1430 列，逐列采集类型、长度、精度、可空、默认值、自增、计算列、主键标记 |
| 外键 | 281 条，全部 `NO_ACTION`，无级联删除 |
| 行数口径 | 精确 = `COUNT(*)` 实测；估算 = `sys.partitions` |

**三条使用提醒：**

1. **行数为 0 的表不是废表。** 它们是软件预置的功能位，代表「功能存在但未启用」。本文用 **空表** 标记，第 8 章给出完整启用状态矩阵——这份矩阵比表结构更能说明现场在用什么、没用什么。
2. **抽样会漏细节。** 1000 行以下的表（如 `Unit` 1046 行）等间隔抽样只能取到 1–2 行，本文出现的样例值仅用于判断字段语义，不能当分布统计。
3. **字段说明分三档**：无标记 = 依据字段名 + 外键 + 样例值可确证；标 **（推断）** = 依据命名与业务语境推测；标 `—` = 纯业务属性，名称已自解释。

---

## 1 实例与数据库概况

| 项目 | 值 |
|---|---|
| 服务器 | `172.22.186.240,1433` |
| 主机名 | `WIN-ONA3OC0HRVH` / `WIN-ONA3OC0HRVH` |
| SQL Server | 15.0.2000.5 RTM Enterprise Edition (64-bit) |
| 数据库 | `AtlasCopco_ToolsNet_Database` |
| 数据库结构版本 | `0x88030000`（十进制 54） |
| 兼容级别 | 150 |
| 排序规则 | `SQL_Latin1_General_CP1_CI_AS` |
| 状态 / 恢复模式 | ONLINE / FULL（完整恢复，日志持续增长） |
| 创建时间 | 2024-10-23 17:21:30 |
| 只读 | False |

**关键判断：**

- 结构版本 54 对应 **ACDC 3.1**（见 `ACDC.SystemInfo.ReleaseVersion`），比官方 8.13.0 文档（结构版本 36）**高 18 个版本**。这解释了为什么现场有 176 张文档未覆盖的表、19 张文档表多了列。
- 数据库建于 **2024-10-23**，最早结果数据 **2024-10-06**，属全新部署后持续写入，未经历跨版本升级。没有历史包袱，但也意味着「文档结构」与「现场结构」从第一天就不一致。
- 恢复模式 FULL，`Result` + `Graph` 合计 7000 万行、约数十 GB，**日志备份策略必须确认**，否则日志盘会先满。

---

## 2 数据库总览

| 指标 | 数值 |
|---|---|
| 用户表 | **265** 张 |
| 总列数 | 1430 列 |
| 总行数 | **612,921,529** 行（约 6.13 亿） |
| 有数据表 | 113 张 |
| 空表 | **152** 张（占 57%） |
| 外键 | 281 条 |

### 2.1 三个 schema 的分工

| Schema | 表数 | 行数 | 定位 |
|---|---|---|---|
| `ACDC` | 174 | 612,869,119 | **采集库主体**：结果、曲线、事件、程序、工具、单元 |
| `ToolsNet` | 59 | 130 | **应用层**：用户、设置、通知推送、报表路径、规则引擎 |
| `TNDC_Legacy` | 32 | 52,280 | **旧控制器兼容层**：PF4000 / PowerMACS / OpenProtocol 键映射与防重 |

> `ACDC` 承载 99.99% 的数据量；`ToolsNet` 只有一百余行（用户 3 个、设置 2 条），说明这套系统在生产现场是「只采不算」：数据一直在进，Web 端的分析、通知、报表几乎没人用。

### 2.2 数据量 Top 20

| 排名 | 表 | 行数 | 列数 | 说明 |
|---|---|---|---|---|
| 1 | `ACDC.ResultToResultExtraInformation` | 74,199,631 | 3 | 结果↔附加信息连接 |
| 2 | `ACDC.ResultExtraInformation` | 74,159,879 | 2 | 结果附加信息 JSON |
| 3 | `ACDC.ResultToGraph` | 47,045,290 | 2 | 结果↔曲线连接 |
| 4 | `ACDC.GraphBase` | 47,022,446 | 19 | 曲线元数据 |
| 5 | `ACDC.Graph` | 47,021,255 | 2 | 曲线数值二进制 |
| 6 | `ACDC.GraphToGraphExtraInformation` | 46,857,024 | 3 | 曲线↔附加信息连接 |
| 7 | `ACDC.GraphExtraInformation` | 46,849,124 | 2 | 曲线附加信息 JSON |
| 8 | `ACDC.ResultToResultIdentifier` | 42,875,365 | 3 | 结果↔标识符连接 |
| 9 | `ACDC.ResultToTool` | 23,460,953 | 2 | 结果↔工具连接 |
| 10 | `ACDC.ResultTightening` | 23,460,345 | 8 | 拧紧结果明细 |
| 11 | `ACDC.ResultIdentification` | 23,460,185 | 4 | 结果标识码 |
| 12 | `ACDC.Result` | 23,452,856 | 14 | 结果主表 |
| 13 | `ACDC.ResultToJobResult` | 22,780,859 | 2 | 结果↔作业批次 |
| 14 | `ACDC.ResultToErrorInformation` | 21,986,330 | 3 | 结果↔错误 |
| 15 | `ACDC.EventToEventExtraInformation` | 10,662,095 | 3 | 事件↔附加信息 |
| 16 | `ACDC.EventExtraInformation` | 10,662,080 | 2 | 事件附加信息 JSON |
| 17 | `ACDC.Event` | 10,662,063 | 8 | 事件主表 |
| 18 | `ACDC.ResultStepIndex` | 7,237,852 | 2 | 结果步骤索引 |
| 19 | `ACDC.JobResult` | 6,467,572 | 9 | 作业批次结果 |
| 20 | `ACDC.FactsForResult` | 1,588,568 | 8 | 结果预聚合事实表 |

**两个数据形态要点：**

- **附加信息比主体数据还大。** `ResultExtraInformation` 7416 万行 > `Result` 2345 万行，平均每条结果挂 3.16 份 JSON。所有「库里没有的字段」都去这里翻，但也意味着**不要对该表做全表 LIKE**，一次就是数十 GB 扫描。
- **曲线是存储成本主因。** `Graph` 4702 万行，每行一个 `image` 二进制；`GraphBase` 又是 4702 万行元数据。按每曲线 2–4 KB 估，曲线数据约 **100–190 GB**，是备份窗口与日志增长的主因。

---

# 3 ACDC 采集库（174 张表）

### 数据写入链路（按现场实际走的路径）

```
控制器（PF6000 / PF8）
   │  OpenProtocol / 专用协议
   ▼
采集服务（DataCollectionService）
   │
   ├─► Result ──┬─► ResultTightening   （拧紧明细：扭矩/角度/贴合角 + 各自判定）
   │            ├─► ResultPress        （压装，0 行）
   │            ├─► ResultFluid        （加注，0 行）
   │            └─► ResultOtherData    （其他，0 行）
   │
   ├─► ResultToGraph ─► GraphBase ─► Graph（GraphValues 二进制）
   │        └─ 注意：ResultToGraph.GraphID 指向 GraphBase.ID，不是 Graph.ID
   │
   ├─► ResultToTool ─► Tool ─► ToolToUnit ─► Unit
   ├─► ResultToResultIdentifier ─► ResultIdentifier
   ├─► ResultToResultExtraInformation ─► ResultExtraInformation（JSON）
   ├─► ResultToErrorInformation ─► ErrorInformation
   ├─► ResultToJobResult ─► JobResult
   └─► FactsForResult（报表预聚合，按 时间×单元×程序×位置×状态 累计）

Event ─► EventCode（事件字典）
   └─► EventToEventExtraInformation ─► EventExtraInformation（JSON，事件参数实际在这里）
```

按业务链路分 12 个域。每表给出实测行数、主键、外键、完整字段表。

## 3.1 结果主链（Result 族）

ToolsNet 的绝对核心。一条结果从控制器上送后，先在 `Result` 落一行总账，再按类型分流到 `ResultTightening` / `ResultPress` / `ResultFluid` / `ResultOtherData`，随后挂上曲线、工具、标识符、错误、批次、班次、附加信息。现场 `Result` 有 2345 万行，`ResultTightening` 2346 万行，两者近乎 1:1——说明这条线上跑的基本全是拧紧工艺，没有压装与加注。

#### `ACDC.Result`　｜　23,452,856 行（精确）　｜　14 列

**作用**：结果主表，一条结果一行。所有查询的起点，记录状态、时间、程序、单元、位置、作业批次。现场比官方文档多 5 列：`UnifiedResultStatusTypeID`（统一状态，0/1/2）、`ChannelNumber`（通道号）、`BatchManipulationTypeID`（批次操作类型）、`BoltNumber`/`BoltName`（螺栓号/名，PC 装配模块用）。

**主键**：`ID`（bigint，自增）

**外键**：6 条 ｜ `BatchManipulationTypeID` → `ACDC.BatchManipulationType.ID`；`PositionID` → `ACDC.Position.ID`；`ProgramID` → `ACDC.Program.ID`；`ResultStatusTypeID` → `ACDC.ResultStatusType.ID`；`UnifiedResultStatusTypeID` → `ACDC.UnifiedResultStatusType.ID`；`UnitID` → `ACDC.Unit.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键，结果唯一标识 |
| 2 | `ResultStatusTypeID` | bigint | 否 |  | 总体判定状态 → ResultStatusType.ID（54 种，含 OK/NOK/低/高/报废/被过滤等） |
| 3 | `ResultSequenceNumber` | bigint | 否 |  | 结果序号，单元内单调递增，采集服务断线续传的去重游标 |
| 4 | `ResultDateTime` | datetime | 否 |  | 结果发生时间（控制器侧时钟） |
| 5 | `ResultInsertDateTime` | datetime | 否 |  | 结果入库时间；与上一列相减即采集延迟 |
| 6 | `ProgramID` | bigint | 否 |  | 拧紧程序 → Program.ID |
| 7 | `UnitID` | bigint | 否 |  | 控制器 → Unit.ID |
| 8 | `PositionID` | bigint | 否 |  | 拧紧位置 → Position.ID |
| 9 | `JobResultID` | bigint | 是 |  | 所属作业批次 → JobResult.ID（单条结果为空） |
| 10 | `UnifiedResultStatusTypeID` | bigint | 否 |  | 统一状态（0 未定义 / 1 OK / 2 NOK），跨工艺归一化用 |
| 11 | `ChannelNumber` | int | 是 |  | 通道号，多通道控制器/多主轴时区分 |
| 12 | `BatchManipulationTypeID` | bigint | 是 |  | 批次操作类型 → BatchManipulationType.ID（增量/减量/重置/旁路） |
| 13 | `BoltNumber` | int | 是 |  | 螺栓号（PC 装配模块使用，普通拧紧为空） |
| 14 | `BoltName` | nvarchar(50) | 是 |  | 螺栓名（PC 装配模块使用） |

#### `ACDC.ResultTightening`　｜　23,460,345 行（精确）　｜　8 列

**作用**：拧紧结果明细，与 `Result` 1:1。存放终点扭矩、终点角度、贴合角三个物理量和各自的判定状态。23,460,345 行几乎等于 `Result` 总量，说明现场结果类型高度单一（纯拧紧，无压装/加注）。

**主键**：`ResultID`（bigint）

**外键**：4 条 ｜ `ResultID` → `ACDC.Result.ID`；`FinalAngleStatusID` → `ACDC.ResultStatusType.ID`；`FinalTorqueStatusID` → `ACDC.ResultStatusType.ID`；`RundownAngleStatusID` → `ACDC.ResultStatusType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ResultID` | bigint | 否 | PK | 结果 → Result.ID，同时是本表主键（1:1） |
| 2 | `FinalAngle` | float | 是 |  | 最终角度（°），从起始点累计 |
| 3 | `FinalTorque` | float | 是 |  | 最终扭矩（N·m） |
| 4 | `FinalAngleStatusID` | bigint | 是 |  | 角度判定 → ResultStatusType.ID |
| 5 | `FinalTorqueStatusID` | bigint | 是 |  | 扭矩判定 → ResultStatusType.ID |
| 6 | `RundownAngle` | float | 是 |  | 贴合角（°），启动到螺纹贴合段 |
| 7 | `RundownAngleStatusID` | bigint | 是 |  | 贴合角判定 → ResultStatusType.ID |
| 8 | `NumberOfPulses` | int | 是 |  | 脉冲数，多脉冲策略下的冲击次数 |

#### `ACDC.ResultPress`　｜　0 行（精确）　｜　13 列　｜　**空表**

**作用**：压装（Press）结果明细，与 `Result` 1:1，存终点压装力、行程、速度、节拍、插入起止位置及判定状态。**现场 0 行**，压装工艺未接入。

**主键**：`ResultID`（bigint）

**外键**：1 条 ｜ `ResultID` → `ACDC.Result.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ResultID` | bigint | 否 | PK | 结果 → Result.ID（1:1，同时是主键） |
| 2 | `FinalForce` | float | 是 |  | 最终压装力（N） |
| 3 | `FinalStroke` | float | 是 |  | 最终行程（mm） |
| 4 | `MeasuredVelocity` | real | 是 |  | 实测压入速度（mm/s） |
| 5 | `CycleTime` | real | 是 |  | 节拍（s） |
| 6 | `InsertionStartPosition` | real | 是 |  | 插入起始位置（mm） |
| 7 | `InsertionEnd` | real | 是 |  | 插入结束位置（mm） |
| 8 | `FinalForceStatusID` | bigint | 是 |  | 压装力判定 → ResultStatusType.ID |
| 9 | `FinalStrokeStatusID` | bigint | 是 |  | 行程判定 → ResultStatusType.ID |
| 10 | `MeasuredVelocityStatusTypeID` | bigint | 是 |  | 速度判定 → ResultStatusType.ID |
| 11 | `CycleTimeStatusTypeID` | bigint | 是 |  | 节拍判定 → ResultStatusType.ID |
| 12 | `InsertionStartPosStatusTypeID` | bigint | 是 |  | 插入起点判定 → ResultStatusType.ID |
| 13 | `InsertionEndStatusTypeID` | bigint | 是 |  | 插入终点判定 → ResultStatusType.ID |

#### `ACDC.ResultFluid`　｜　0 行（精确）　｜　14 列　｜　**空表**

**作用**：加注（Fluid）结果明细，与 `Result` 1:1。现场扩到 14 列：真空度、加注量、体积、计算体积、两路平均压力及各自状态。**现场 0 行**，加注工艺未接入。

**主键**：`ResultID`（bigint）

**外键**：4 条 ｜ `FluidFillLevelStatusID` → `ACDC.ResultStatusType.ID`；`ResultID` → `ACDC.Result.ID`；`VacuumCheckLevelStatusID` → `ACDC.ResultStatusType.ID`；`ResultStatusTypeID` → `ACDC.ResultStatusType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ResultID` | bigint | 否 | PK | 结果 → Result.ID（1:1，同时是主键） |
| 2 | `VacuumCheckLevel` | float | 是 |  | 真空检测值（真空度/负压） |
| 3 | `VacuumCheckLevelStatusID` | bigint | 是 |  | 真空检测判定 → ResultStatusType.ID |
| 4 | `FluidFillLevel` | float | 是 |  | 加注液位/加注量 |
| 5 | `FluidFillLevelStatusID` | bigint | 是 |  | 加注量判定 → ResultStatusType.ID |
| 6 | `ResultStatusTypeID` | bigint | 是 |  | 加注总体判定 → ResultStatusType.ID |
| 7 | `Volume` | float | 是 |  | 实测体积（ml） |
| 8 | `VolumeStatusId` | bigint | 是 |  | 体积判定 → ResultStatusType.ID |
| 9 | `CalculatedVolume` | float | 是 |  | 计算体积（按温度/压力折算） |
| 10 | `CalculatedVolumeStatusID` | bigint | 是 |  | 计算体积判定 → ResultStatusType.ID |
| 11 | `AveragePressure1` | float | 是 |  | 第一路平均压力（bar） |
| 12 | `AveragePressure1StatusID` | bigint | 是 |  | 第一路压力判定 → ResultStatusType.ID |
| 13 | `AveragePressure2` | float | 是 |  | 第二路平均压力（bar） |
| 14 | `AveragePressure2StatusID` | bigint | 是 |  | 第二路压力判定 → ResultStatusType.ID |

#### `ACDC.ResultOtherData`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：其他类型结果的 JSON 兜底表，`ResultInformation` 存 nvarchar(MAX)。**现场 0 行**，说明没有落到“其他”类型的结果。

**主键**：`ResultID`（bigint）

**外键**：1 条 ｜ `ResultID` → `ACDC.Result.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ResultID` | bigint | 否 | PK | → `ACDC.Result.ID` |
| 2 | `ResultInformation` | nvarchar(MAX) | 是 |  | 结果的其他数据（JSON） |

#### `ACDC.ResultStatusType`　｜　54 行（精确）　｜　3 列

**作用**：结果判定状态字典，54 行。**ID 有负数**（-1 未定义、-10 被过滤的 NOK），0=OK、2=NOK、5=低、6=高、51=报废。做质量统计时不要用 `ID > 0` 过滤，会漏掉负值状态。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 状态码（含负数：-1 未定义、-10 被过滤 NOK） |
| 2 | `ShortDescription` | nvarchar(50) | 否 |  | 状态英文名（OK / NOK / Low / High / Scrapped 等） |
| 3 | `LanguageConstant` | nvarchar(50) | 否 |  | 状态名的多语言键 |

#### `ACDC.UnifiedResultStatusType`　｜　3 行（精确）　｜　3 列

**作用**：统一结果状态字典，仅 3 行（0 未定义 / 1 OK / 2 NOK）。`Result.UnifiedResultStatusTypeID` 指向它，是给上层报表用的“三态”归一化字段，跨工艺类型可比。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 自增主键 |
| 2 | `ShortDescription` | nvarchar(50) | 否 |  | 统一状态名（Undefined / OK / NOK） |
| 3 | `LanguageConstant` | nvarchar(50) | 否 |  | 多语言资源键（界面显示用，不含正文） |

#### `ACDC.ResultIdentification`　｜　23,460,185 行（精确）　｜　4 列

**作用**：结果标识码表（同上）。

**主键**：`ResultIdentificationCode`（uniqueidentifier）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ResultIdentificationCode` | uniqueidentifier | 否 | PK | 标识码（GUID，主键），尾部嵌结果 ID |
| 2 | `ResultID` | bigint | 是 |  | 结果 → Result.ID（近似 1:1，无物理外键） |
| 3 | `InsertDateTime` | datetime | 否 |  | 标识码生成时间 |
| 4 | `BoltDetailResultID` | bigint | 是 |  | 螺栓级结果 → PcBoltDetailResult.ID（模块未启用） |

#### `ACDC.ResultIdentifier`　｜　57,699 行（精确）　｜　4 列

**作用**：结果标识符正文，如 VIN、车身号、条码。一行一个标识符值，通过 `ResultToResultIdentifier` 挂到结果上。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `ResultIdentifierTypeID` → `ACDC.ResultIdentifierType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Identifier` | nvarchar(1024) | 否 |  | 业务标识符 |
| 3 | `ResultIdentifierTypeID` | bigint | 是 |  | 标识符类型 → ACDC.ResultIdentifierType.ID |
| 5 | `IdentifierCheckSum` | int | 否 |  | 标识符校验和 |

#### `ACDC.ResultIdentifierType`　｜　6 行（精确）　｜　5 列

**作用**：标识符类型字典，6 行。`ResultIdentifierTypeCode` 是类型编码（VIN/Barcode 等），`IsStandard` 区分标准类型与自定义类型。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ResultIdentifierTypeCode` | varchar(30) | 否 |  | 标识符类型编码（VIN/条码等） |
| 3 | `IsStandard` | smallint | 否 |  | 是否标准类型 |
| 4 | `LanguageConstant` | nvarchar(255) | 否 |  | 多语言资源键（界面显示用，不含正文） |
| 5 | `Description` | nvarchar(100) | 是 |  | 描述 |

#### `ACDC.ResultToResultIdentifier`　｜　42,875,365 行（精确）　｜　3 列

**作用**：结果↔标识符连接表，4287 万行。一条结果可挂多个标识符（如 VIN + 工位码），故行数远大于结果行数。

**主键**：`ResultID`（bigint） + `ResultIdentifierID`（bigint）

**外键**：2 条 ｜ `ResultID` → `ACDC.Result.ID`；`ResultIdentifierID` → `ACDC.ResultIdentifier.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ResultID` | bigint | 否 | PK | → `ACDC.Result.ID` |
| 2 | `ResultIdentifierID` | bigint | 否 | PK | 标识符 → ACDC.ResultIdentifier.ID |
| 3 | `SortOrder` | int | 否 |  | 排序号 |

#### `ACDC.ResultToTool`　｜　23,460,953 行（精确）　｜　2 列

**作用**：结果↔工具连接表，2346 万行。**`ResultID` 是主键，所以一条结果只能挂一把枪**。这是从结果倒查序列号的唯一入口。

**主键**：`ResultID`（bigint） + `ToolID`（bigint）

**外键**：2 条 ｜ `ResultID` → `ACDC.Result.ID`；`ToolID` → `ACDC.Tool.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ResultID` | bigint | 否 | PK | → `ACDC.Result.ID` |
| 2 | `ToolID` | bigint | 否 | PK | → `ACDC.Tool.ID` |

#### `ACDC.ResultToJobResult`　｜　22,780,859 行（精确）　｜　2 列

**作用**：结果↔作业批次连接表，2278 万行。Job（多程序批次/Multistage）与单条结果的归属关系。

**主键**：`ResultID`（bigint）

**外键**：2 条 ｜ `JobResultID` → `ACDC.JobResult.ID`；`ResultID` → `ACDC.Result.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ResultID` | bigint | 否 | PK | → `ACDC.Result.ID` |
| 2 | `JobResultID` | bigint | 否 |  | → `ACDC.JobResult.ID` |

#### `ACDC.JobResult`　｜　6,467,572 行（精确）　｜　9 列

**作用**：作业批次结果，647 万行。一行代表一次 Job 执行，记录起止时间、状态、执行序号。现场多一列 `SequenceJobID`（嵌套 Job 的父序号）。

**主键**：`ID`（bigint，自增）

**外键**：3 条 ｜ `JobResultStatusTypeID` → `ACDC.JobResultStatusType.ID`；`ProgramID` → `ACDC.Program.ID`；`UnitID` → `ACDC.Unit.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ProgramID` | bigint | 否 |  | Job 程序 → Program.ID |
| 3 | `SequenceNumber` | bigint | 否 |  | 作业执行序号 |
| 4 | `JobStartTime` | datetime | 否 |  | 作业开始时间 |
| 5 | `JobEndTime` | datetime | 是 |  | 作业结束时间（进行中为空） |
| 6 | `JobResultStatusTypeID` | bigint | 否 |  | 作业状态 → JobResultStatusType.ID（未完成/OK/NOK/中止） |
| 7 | `UnitID` | bigint | 是 |  | 控制器 → Unit.ID |
| 8 | `JobResultIdentifier` | nvarchar(255) | 是 |  | 作业标识符（批次号/VIN 等） |
| 9 | `SequenceJobID` | bigint | 是 |  | 嵌套 Job 的父作业序号（现场新增列） |

#### `ACDC.JobResultStatusType`　｜　4 行（精确）　｜　3 列

**作用**：作业批次状态字典，4 行：1 未完成 / 2 OK / 3 NOK / 4 中止。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ShortDescription` | nvarchar(100) | 否 |  | 简称（界面显示） |
| 3 | `LanguageConstant` | varchar(100) | 否 |  | 多语言资源键（界面显示用，不含正文） |

#### `ACDC.ResultToErrorInformation`　｜　21,986,330 行（精确）　｜　3 列

**作用**：结果↔错误信息连接表，2199 万行。一条结果可关联多个错误位。

**主键**：`ResultID`（bigint） + `ErrorInformationID`（bigint）

**外键**：2 条 ｜ `ErrorInformationID` → `ACDC.ErrorInformation.ID`；`ResultID` → `ACDC.Result.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ResultID` | bigint | 否 | PK | → `ACDC.Result.ID` |
| 2 | `ErrorInformationID` | bigint | 否 | PK | 错误信息 → ACDC.ErrorInformation.ID |
| 3 | `SortOrder` | int | 否 |  | 排序号 |

#### `ACDC.ErrorInformation`　｜　1,474 行（精确）　｜　6 列

**作用**：错误信息正文，1474 行。记录 ErrorBit 与系统类型的组合含义，是“这条结果为什么 NOK”的字典侧解释。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `PropertyType` → `ACDC.ErrorPropertyType.ID`；`SystemTypeID` → `ACDC.SystemType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ErrorBit` | int | 否 |  | 错误位（位图） |
| 3 | `ShortDescription` | nvarchar(100) | 是 |  | 简称（界面显示） |
| 4 | `LanguageCOnstant` | nvarchar(250) | 是 |  | — |
| 5 | `SystemTypeID` | bigint | 否 |  | → `ACDC.SystemType.ID` |
| 6 | `PropertyType` | bigint | 否 |  | 错误属性类型 → ErrorPropertyType |

#### `ACDC.ErrorPropertyType`　｜　3 行（精确）　｜　2 列

**作用**：错误属性类型字典，3 行。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 自增主键 |
| 2 | `Description` | nvarchar(100) | 否 |  | 描述 |

#### `ACDC.ResultToShift`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：结果↔班次连接表。**现场 0 行**——班次功能未启用，`Shift` 系列四张表也全空。

**主键**：`ResultID`（bigint） + `ShiftID`（bigint）

**外键**：2 条 ｜ `ResultID` → `ACDC.Result.ID`；`ShiftID` → `ACDC.Shift.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ResultID` | bigint | 否 | PK | → `ACDC.Result.ID` |
| 2 | `ShiftID` | bigint | 否 | PK | 班次 → ACDC.Shift.ID |

#### `ACDC.Shift`　｜　0 行（精确）　｜　5 列　｜　**空表**

**作用**：班次定义表（班次名、起止时刻）。**现场 0 行**，未启用。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ShiftStartTime` | datetime | 否 |  | 班次开始时刻 |
| 3 | `ShiftEndTime` | datetime | 否 |  | 班次结束时刻 |
| 4 | `Name` | nvarchar(50) | 否 |  | 名称 |
| 5 | `Description` | nvarchar(255) | 是 |  | 描述 |

#### `ACDC.ShiftGroup`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：班次组。**现场 0 行**，未启用。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Name` | nvarchar(50) | 否 |  | 名称 |
| 3 | `Description` | nvarchar(255) | 是 |  | 描述 |
| 4 | `IsHidden` | bit | 是 |  | 布尔标志 |

#### `ACDC.ShiftGroupStructure`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：班次组的层级结构（父子组）。**现场 0 行**，未启用。

**主键**：`ParentShiftGroupID`（bigint） + `ChildShiftGroupID`（bigint）

**外键**：2 条 ｜ `ChildShiftGroupID` → `ACDC.ShiftGroup.ID`；`ParentShiftGroupID` → `ACDC.ShiftGroup.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ParentShiftGroupID` | bigint | 否 | PK | 父班次组 → ACDC.ShiftGroup.ID |
| 2 | `ChildShiftGroupID` | bigint | 否 | PK | 子班次组 → ACDC.ShiftGroup.ID |

#### `ACDC.ShiftToShiftGroup`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：班次↔班次组连接。**现场 0 行**，未启用。

**主键**：`ShiftID`（bigint） + `ShiftGroupID`（bigint）

**外键**：2 条 ｜ `ShiftID` → `ACDC.Shift.ID`；`ShiftGroupID` → `ACDC.ShiftGroup.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ShiftID` | bigint | 否 | PK | 班次 → ACDC.Shift.ID |
| 2 | `ShiftGroupID` | bigint | 否 | PK | 班次组 → ACDC.ShiftGroup.ID |

#### `ACDC.ResultToDeviceLocation`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：结果↔设备位置连接表。**现场 0 行**——设备位置（厂房/线/工位）模块未启用。

**主键**：`ResultID`（bigint） + `DeviceLocationID`（bigint）

**外键**：2 条 ｜ `DeviceLocationID` → `ACDC.DeviceLocation.ID`；`ResultID` → `ACDC.Result.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ResultID` | bigint | 否 | PK | → `ACDC.Result.ID` |
| 2 | `DeviceLocationID` | bigint | 否 | PK | → `ACDC.DeviceLocation.ID` |

#### `ACDC.DeviceLocation`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：设备位置主表，挂在“厂房位置”与“产品变型位置”两个维度上。**现场 0 行**，未启用。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `DeviceLocationInFactoryID` → `ACDC.DeviceLocationInFactory.ID`；`DeviceLocationInProductVariantID` → `ACDC.DeviceLocationInProductVariant.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `DeviceLocationInFactoryID` | bigint | 是 |  | → `ACDC.DeviceLocationInFactory.ID` |
| 3 | `DeviceLocationInProductVariantID` | bigint | 是 |  | → `ACDC.DeviceLocationInProductVariant.ID` |

#### `ACDC.DeviceLocationInFactory`　｜　0 行（精确）　｜　5 列　｜　**空表**

**作用**：厂内位置（厂房 Building / 线 Line / 线段 LineSegment / 工作单元 WorkCell）。**现场 0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Building` | nvarchar(210) | 是 |  | 厂房 |
| 3 | `Line` | nvarchar(210) | 是 |  | 生产线 |
| 4 | `LineSegment` | nvarchar(210) | 是 |  | 线段 |
| 5 | `WorkCell` | nvarchar(210) | 是 |  | 工作单元/工位 |

#### `ACDC.DeviceLocationInProductVariant`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：产品变型位置（产品区域 ProductZone / 接头位置 JointCase）。**现场 0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ProductZone` | nvarchar(210) | 是 |  | 产品区域（前舱/后舱等） |
| 3 | `JointCase` | nvarchar(210) | 是 |  | 接头工况（接头类型/位置） |

#### `ACDC.ResultWithDataHold`　｜　57,722 行（精确）　｜　2 列

**作用**：结果的数据保持标记表，5.7 万行。`DataHoldIdentifier` 表示该结果属于哪个“数据保持”批次，供追溯/隔离用。

**主键**：`ResultID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ResultID` | bigint | 否 | PK | Result 标识（无显式外键约束） |
| 2 | `DataHoldIdentifier` | int | 否 |  | 数据保持批次标识 |

#### `ACDC.ResultToReferenceResult`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：结果↔参考结果连接表。**现场 0 行**——参考结果比对功能未启用。

**主键**：`OriginalResultID`（bigint） + `ReferenceResultID`（bigint）

**外键**：2 条 ｜ `OriginalResultID` → `ACDC.Result.ID`；`ReferenceResultID` → `ACDC.Result.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `OriginalResultID` | bigint | 否 | PK | 原始结果 → ACDC.Result.ID |
| 2 | `ReferenceResultID` | bigint | 否 | PK | → `ACDC.Result.ID` |

#### `ACDC.UnBoundReferenceResult`　｜　0 行（精确）　｜　8 列　｜　**空表**

**作用**：未绑定参考结果（先入库、后与结果建立关联）。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `OriginalResultID` → `ACDC.Result.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `OriginalResultID` | bigint | 否 |  | 原始结果 → ACDC.Result.ID |
| 3 | `UnitIdentifier` | nvarchar(255) | 否 |  | 单元标识（GUID 部分） |
| 4 | `ProgramIdentifier` | nvarchar(255) | 否 |  | — |
| 5 | `ProgramVersion` | nvarchar(50) | 否 |  | 程序版本号 |
| 6 | `PositionIdentifier` | nvarchar(50) | 否 |  | — |
| 7 | `ResultSequenceNumber` | bigint | 否 |  | 参考结果序号 |
| 8 | `ResultDateTime` | datetime | 否 |  | 时间 |

#### `ACDC.ResultToHistory`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：结果↔历史快照连接表。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `HistoryID` → `ACDC.History.ID`；`ResultID` → `ACDC.Result.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ResultID` | bigint | 否 |  | → `ACDC.Result.ID` |
| 3 | `HistoryID` | bigint | 否 |  | → `ACDC.History.ID` |

#### `ACDC.History`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：历史快照头表，`Created` 记录快照生成时间。**现场 0 行**——实体变更历史功能未启用。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Created` | datetime | 否 |  | 创建时间 |

#### `ACDC.HistoryData`　｜　0 行（精确）　｜　8 列　｜　**空表**

**作用**：历史快照数据体，按 `HistoryDataType` 分 string/array/decimal/bool 四种值列。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：3 条 ｜ `HistoryCategoryID` → `ACDC.HistoryCategory.ID`；`HistoryDataTypeID` → `ACDC.HistoryDataType.ID`；`HistoryID` → `ACDC.History.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `HistoryID` | bigint | 否 |  | 历史快照 → History.ID |
| 3 | `HistoryCategoryID` | bigint | 否 |  | 快照分类 → HistoryCategory.ID |
| 4 | `HistoryDataTypeID` | bigint | 否 |  | 值类型 → HistoryDataType.ID |
| 5 | `ValueString` | nvarchar(MAX) | 是 |  | 快照值（文本） |
| 6 | `ValueArray` | nvarchar(MAX) | 是 |  | 快照值（数组，JSON） |
| 7 | `ValueDecimal` | float | 是 |  | 快照值（数值） |
| 8 | `ValueBool` | int | 是 |  | 快照值（布尔） |

#### `ACDC.HistoryCategory`　｜　6 行（精确）　｜　3 列

**作用**：历史快照分类字典，6 行（单元/程序/工具等）。**数据表为空**。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 自增主键 |
| 2 | `ShortDescription` | nvarchar(50) | 否 |  | 简称（界面显示） |
| 3 | `LanguageConstant` | nvarchar(50) | 否 |  | 多语言资源键（界面显示用，不含正文） |

#### `ACDC.HistoryDataType`　｜　4 行（精确）　｜　3 列

**作用**：历史快照值类型字典，4 行。**数据表为空**。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 自增主键 |
| 2 | `ShortDescription` | nvarchar(50) | 否 |  | 简称（界面显示） |
| 3 | `LanguageConstant` | nvarchar(50) | 否 |  | 多语言资源键（界面显示用，不含正文） |

## 3.2 结果扩展值（ResultValue / ResultStep 族）

固定列放不下的通道值，按数据类型拆成 float / int / string 三张表，靠 `ResultValueType` 字典解释含义。步骤信息在官方 8.13 里是 `ResultStep` + `ResultStepValue*` 五张表，**但现场 `ResultStep` 系列全部为 0 行**，实际只用 `ResultStepIndex` 记录“这条结果有几道步骤”，步骤级的曲线与参数靠 `GraphBase.StepResultIndex` 关联。这是现场与官方文档最实质的架构差异之一。

#### `ACDC.ResultExtraInformation`　｜　74,159,879 行（估算）　｜　2 列

**作用**：结果附加信息的正文，7416 万行，是**全库第一大表**。`Information` 为 nvarchar(MAX) JSON，形如 `{"ResultType":1,"Worktask":{"Name":"HMI Tightening","Id":...}}`。新版采集服务把所有非固定列信息都塞进这里，是“找不到字段就去这里翻 JSON”的兜底。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Information` | nvarchar(MAX) | 是 |  | 附加信息 JSON 正文（worktask、program、batch 等载荷） |

#### `ACDC.ExtraInformationType`　｜　18 行（精确）　｜　2 列

**作用**：附加信息类型字典，18 行。区分 worktask、program、batch 等 JSON 载荷类别。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 自增主键 |
| 2 | `Name` | nvarchar(100) | 否 |  | 名称 |

#### `ACDC.ResultToResultExtraInformation`　｜　74,199,631 行（精确）　｜　3 列

**作用**：结果↔附加信息连接表，7420 万行，**全库第二大表**。主键是 (`ResultID`,`ExtraInformationTypeID`)，即一条结果每种类型只挂一份附加信息。

**主键**：`ResultID`（bigint） + `ExtraInformationTypeID`（bigint）

**外键**：3 条 ｜ `ResultID` → `ACDC.Result.ID`；`ResultExtraInformationID` → `ACDC.ResultExtraInformation.ID`；`ExtraInformationTypeID` → `ACDC.ExtraInformationType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ResultID` | bigint | 否 | PK | 结果 → Result.ID（联合主键） |
| 2 | `ExtraInformationTypeID` | bigint | 否 | PK | 附加信息类型 → ExtraInformationType.ID（联合主键） |
| 3 | `ResultExtraInformationID` | bigint | 否 |  | 附加信息正文 → ResultExtraInformation.ID |

#### `ACDC.ResultExtraParameterType`　｜　0 行（精确）　｜　7 列　｜　**空表**

**作用**：结果附加参数类型字典（旧版扩展通道）。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `ParameterGroupingID` → `ACDC.ParameterGrouping.ID`；`SystemTypeID` → `ACDC.SystemType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `SystemTypeID` | bigint | 否 |  | → `ACDC.SystemType.ID` |
| 3 | `ParameterNumber` | bigint | 否 |  | 参数序号（系统内编号） |
| 4 | `ConversionRule` | varchar(30) | 是 |  | 单位换算规则（JSON） |
| 5 | `ShortDescription` | nvarchar(255) | 是 |  | 简称（界面显示） |
| 6 | `LanguageConstant` | nvarchar(255) | 是 |  | 多语言资源键（界面显示用，不含正文） |
| 7 | `ParameterGroupingID` | bigint | 是 |  | → `ACDC.ParameterGrouping.ID` |

#### `ACDC.ResultExtraParamTypeLookup`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：结果附加参数值→多语言键的翻译表。**现场 0 行**。

**主键**：`ResultExtraParameterTypeID`（bigint） + `ItemValue`（int）

**外键**：1 条 ｜ `ResultExtraParameterTypeID` → `ACDC.ResultExtraParameterType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ResultExtraParameterTypeID` | bigint | 否 | PK | → `ACDC.ResultExtraParameterType.ID` |
| 2 | `ItemValue` | int | 否 | PK | 参数值 |
| 3 | `LanguageConstant` | nvarchar(255) | 是 |  | 多语言资源键（界面显示用，不含正文） |

#### `ACDC.ResultValueFloat`　｜　93,944 行（精确）　｜　4 列

**作用**：结果扩展值（浮点），9.4 万行。`ResultValueTypeID` 解释这一行是什么通道，`ItemValue` 是值。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `ResultID` → `ACDC.Result.ID`；`ResultValueTypeID` → `ACDC.ResultValueType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ResultID` | bigint | 否 |  | 结果 → Result.ID |
| 3 | `ResultValueTypeID` | bigint | 否 |  | 值类型 → ResultValueType.ID（决定这是哪个通道） |
| 4 | `ItemValue` | float | 否 |  | 通道值（浮点） |

#### `ACDC.ResultValueInteger`　｜　281,832 行（精确）　｜　4 列

**作用**：结果扩展值（整数），28.2 万行。存批次计数、拧紧次数这类整型通道。

**主键**：`ID`（bigint，自增）

**外键**：4 条 ｜ `ResultID` → `ACDC.Result.ID`；`ResultValueTypeID` → `ACDC.ResultValueIntegerLookup.ResultValueTypeID`；`ItemValue` → `ACDC.ResultValueIntegerLookup.ResultItemValue`；`ResultValueTypeID` → `ACDC.ResultValueType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ResultID` | bigint | 否 |  | 结果 → Result.ID |
| 3 | `ResultValueTypeID` | bigint | 否 |  | 值类型 → ResultValueType.ID |
| 4 | `ItemValue` | int | 否 |  | 通道值（整数） |

#### `ACDC.ResultValueString`　｜　187,888 行（精确）　｜　4 列

**作用**：结果扩展值（字符串），18.8 万行。存批次号、工单号这类文本通道。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `ResultID` → `ACDC.Result.ID`；`ResultValueTypeID` → `ACDC.ResultValueType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ResultID` | bigint | 否 |  | 结果 → Result.ID |
| 3 | `ResultValueTypeID` | bigint | 否 |  | 值类型 → ResultValueType.ID |
| 4 | `ItemValue` | nvarchar(50) | 否 |  | 通道值（文本） |

#### `ACDC.ResultValueType`　｜　3,475 行（精确）　｜　5 列

**作用**：扩展值类型字典，3475 行，按 `SystemTypeID` + `ExternalID` 定位。样例含 `FINAL_TORQUE`、`Current Batch`，是“通道号 → 人类可读名”的唯一权威来源。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `SystemTypeID` → `ACDC.SystemType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 类型主键 |
| 2 | `SystemTypeID` | bigint | 否 |  | 系统类型 → SystemType.ID |
| 3 | `ExternalID` | int | 否 |  | 控制器侧通道编号 |
| 4 | `ShortDescription` | nvarchar(1000) | 是 |  | 通道名（如 FINAL_TORQUE、Current Batch） |
| 5 | `LanguageConstant` | nvarchar(1000) | 是 |  | 通道名的多语言键 |

#### `ACDC.ResultValueIntegerLookup`　｜　236 行（精确）　｜　4 列

**作用**：整型扩展值→描述文本的翻译表，236 行（如状态码 3 → “已确认”）。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `ResultValueTypeID` → `ACDC.ResultValueType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ResultValueTypeID` | bigint | 是 |  | → `ACDC.ResultValueType.ID` |
| 3 | `ResultItemValue` | int | 是 |  | 值 |
| 4 | `LanguageConstant` | nvarchar(250) | 是 |  | 多语言资源键（界面显示用，不含正文） |

#### `ACDC.ResultValueSortOrder`　｜　214 行（精确）　｜　5 列

**作用**：扩展值在 Web 界面的分组与排序（Section / Grouping / SortOrder），214 行。纯展示配置。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `ResultValueTypeID` → `ACDC.ResultValueType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ResultValueTypeID` | bigint | 否 |  | 值类型 → ResultValueType.ID |
| 3 | `Section` | int | 否 |  | 界面分区 |
| 4 | `Grouping` | int | 否 |  | 分区内分组 |
| 5 | `SortOrder` | int | 否 |  | 排序号 |

#### `ACDC.ResultStepIndex`　｜　7,237,852 行（精确）　｜　2 列

**作用**：结果→步骤索引，724 万行。只记 (`ResultID`,`StepIndex`)，说明该结果有几道步骤。**现场用它替代了官方的 `ResultStep` 体系**，步骤明细要看 `GraphBase.StepResultIndex` 对应的曲线。

**主键**：`ResultID`（bigint） + `StepIndex`（int）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ResultID` | bigint | 否 | PK | 结果 → Result.ID（联合主键） |
| 2 | `StepIndex` | int | 否 | PK | 步骤序号（从 1 开始；种数即该结果的步骤数） |

#### `ACDC.ResultStep`　｜　0 行（精确）　｜　6 列　｜　**空表**

**作用**：步骤主表（StepLevel / LevelSequence 表示层级）。**现场 0 行**，已被 `ResultStepIndex` 取代。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `ResultID` → `ACDC.Result.ID`；`ResultStepID` → `ACDC.ResultStep.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `StepIndex` | int | 否 |  | 步骤序号 |
| 3 | `StepLevel` | int | 否 |  | 步骤层级（多级步骤） |
| 4 | `LevelSequence` | int | 否 |  | 同层级内顺序 |
| 5 | `ResultID` | bigint | 否 |  | 结果 → Result.ID |
| 6 | `ResultStepID` | bigint | 是 |  | 父步骤 → ResultStep.ID（层级嵌套） |

#### `ACDC.ResultStepValueFloat`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：步骤值（浮点）。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `ResultStepID` → `ACDC.ResultStep.ID`；`ResultStepValueTypeID` → `ACDC.ResultStepValueType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ResultStepID` | bigint | 否 |  | → `ACDC.ResultStep.ID` |
| 3 | `ResultStepValueTypeID` | bigint | 否 |  | → `ACDC.ResultStepValueType.ID` |
| 4 | `StepItemValue` | float | 否 |  | 值 |

#### `ACDC.ResultStepValueInteger`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：步骤值（整数）。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：4 条 ｜ `ResultStepID` → `ACDC.ResultStep.ID`；`ResultStepValueTypeID` → `ACDC.ResultStepValueIntegerLookup.ResultStepValueTypeID`；`StepItemValue` → `ACDC.ResultStepValueIntegerLookup.ResultStepItemValue`；`ResultStepValueTypeID` → `ACDC.ResultStepValueType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ResultStepID` | bigint | 否 |  | → `ACDC.ResultStep.ID` |
| 3 | `ResultStepValueTypeID` | bigint | 否 |  | → `ACDC.ResultStepValueType.ID` |
| 4 | `StepItemValue` | int | 否 |  | → `ACDC.ResultStepValueIntegerLookup.ResultStepItemValue` |

#### `ACDC.ResultStepValueString`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：步骤值（字符串）。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `ResultStepID` → `ACDC.ResultStep.ID`；`ResultStepValueTypeID` → `ACDC.ResultStepValueType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ResultStepID` | bigint | 否 |  | → `ACDC.ResultStep.ID` |
| 3 | `ResultStepValueTypeID` | bigint | 否 |  | → `ACDC.ResultStepValueType.ID` |
| 4 | `StepItemValue` | nvarchar(50) | 否 |  | 值 |

#### `ACDC.ResultStepValueType`　｜　2,267 行（精确）　｜　5 列

**作用**：步骤值类型字典，2267 行。表有数据但值表为空，说明字典随软件预置。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `SystemTypeID` → `ACDC.SystemType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ExternalID` | int | 否 |  | 外部系统编号 |
| 3 | `ShortDescription` | nvarchar(100) | 是 |  | 简称（界面显示） |
| 4 | `LanguageConstant` | nvarchar(250) | 是 |  | 多语言资源键（界面显示用，不含正文） |
| 5 | `SystemTypeID` | bigint | 否 |  | → `ACDC.SystemType.ID` |

#### `ACDC.ResultStepValueIntegerLookup`　｜　232 行（精确）　｜　4 列

**作用**：步骤整型值→描述文本翻译表，232 行。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `ResultStepValueTypeID` → `ACDC.ResultStepValueType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ResultStepValueTypeID` | bigint | 是 |  | → `ACDC.ResultStepValueType.ID` |
| 3 | `ResultStepItemValue` | int | 是 |  | 值 |
| 4 | `LanguageConstant` | nvarchar(250) | 是 |  | 多语言资源键（界面显示用，不含正文） |

#### `ACDC.StepValueListLookup`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：步骤值候选列表（某单元/程序/步骤下可选的参数值）。**现场 0 行**。

**主键**：`UnitID`（bigint） + `ProgramID`（bigint） + `StepIndex`（int） + `ResultStepValueTypeID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `UnitID` | bigint | 否 | PK | 控制器 → Unit.ID |
| 2 | `ProgramID` | bigint | 否 | PK | 程序 → Program.ID |
| 3 | `StepIndex` | int | 否 | PK | 步骤序号 |
| 4 | `ResultStepValueTypeID` | bigint | 否 | PK | 步骤值类型 → ResultStepValueType.ID |

## 3.3 曲线族（Graph）

扭矩-角度-时间曲线的存储。**现场 `Graph` 表已经被裁到只剩 2 列（`ID` + `GraphValues`）**，官方文档里标注“后续版本将删除”的那 8 个冗余列已经删掉了。所有元数据集中在 `GraphBase`（19 列，比文档多 3 列）。4700 万条曲线意味着几乎每条拧紧结果都带一条曲线，存储压力主要来自 `GraphValues` 的 `image` 二进制。

#### `ACDC.Graph`　｜　47,021,255 行（精确）　｜　2 列

**作用**：曲线数值表，4702 万行。**现场只剩 2 列：`ID` + `GraphValues`（image 二进制）**，官方文档中标注“将删除”的 8 个元数据列已被实际删除。取曲线必须配 `GraphBase` 的换算系数。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 自增主键（与 GraphBase.ID 是两套独立序列，不可混用） |
| 2 | `GraphValues` | image | 否 |  | 曲线数据体（image）：按 SampleTime 等间隔的原始值数组，需乘 GraphBase 的换算系数 |

#### `ACDC.GraphBase`　｜　47,022,446 行（精确）　｜　19 列

**作用**：曲线元数据表，4702 万行，19 列。存曲线类型、采样间隔、角度/扭矩换算系数、起止时间、参考包络上下限。现场比文档多 3 列：`GradientFactor`（梯度换算系数）、`StepResultIndex`（所属步骤序号）、`ConnectWithPrevious`（是否与上一条曲线连成一条，多步骤曲线拼接用）。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `GraphTypeID` → `ACDC.GraphType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键；ResultToGraph.GraphID 指向这里 |
| 2 | `GraphTypeID` | bigint | 否 |  | 曲线类型 → GraphType.ID（扭矩-时间 / 扭矩-角度 等） |
| 3 | `StringKey` | nvarchar(255) | 是 |  | 曲线的业务字符串键（控制器侧生成的复合键，便于外部对齐） |
| 4 | `SequenceNumber` | bigint | 是 |  | 曲线序号，同一结果内多条曲线的顺序 |
| 5 | `ResultTime` | datetime | 是 |  | 曲线所属结果的发生时间（冗余自 Result） |
| 6 | `SampleTime` | real | 是 |  | 采样间隔（秒）；曲线点距 = 该值 |
| 7 | `AngleOffset` | real | 是 |  | 角度零点偏移：原始值 - 偏移 = 0° |
| 8 | `AngleFactor` | float | 是 |  | 角度换算系数：原始值 × 系数 = 度 |
| 9 | `TorqueFactor` | float | 是 |  | 扭矩换算系数：原始值 × 系数 = N·m |
| 10 | `StartTime` | real | 是 |  | 曲线起点（秒，相对拧紧开始） |
| 11 | `EndTime` | real | 是 |  | 曲线终点（秒） |
| 12 | `AngleLimitOffset` | float | 是 |  | 角度轴限值偏移，画参考包络时用 |
| 13 | `TorqueLimitOffset` | float | 是 |  | 扭矩轴限值偏移，画参考包络时用 |
| 14 | `MinLimit` | float | 是 |  | 参考曲线包络下沿 |
| 15 | `MaxLimit` | float | 是 |  | 参考曲线包络上沿 |
| 16 | `CurrentFactor` | float | 是 |  | 电流换算系数（部分控制器上送电流曲线） |
| 17 | `GradientFactor` | float | 是 |  | 梯度换算系数，用于扭矩斜率/梯度曲线 |
| 18 | `StepResultIndex` | int | 是 |  | 所属步骤序号；多步骤拧紧时区分每一段曲线 |
| 19 | `ConnectWithPrevious` | bit | 是 |  | 是否与上一段曲线连成一条（多步骤拼接显示） |

#### `ACDC.GraphType`　｜　20 行（精确）　｜　3 列

**作用**：曲线类型字典，20 行。定义“扭矩-时间”“扭矩-角度”“角度-时间”等曲线语义，是解读 `GraphValues` 的前提。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ShortDescription` | nvarchar(100) | 是 |  | 简称（界面显示） |
| 3 | `LanguageConstant` | nvarchar(100) | 是 |  | 多语言资源键（界面显示用，不含正文） |

#### `ACDC.GraphExtraInformation`　｜　46,849,124 行（估算）　｜　2 列

**作用**：曲线附加信息正文（JSON），4685 万行，与曲线近乎 1:1。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Information` | nvarchar(MAX) | 是 |  | 曲线附加信息 JSON |

#### `ACDC.GraphToGraphExtraInformation`　｜　46,857,024 行（精确）　｜　3 列

**作用**：曲线↔附加信息连接表，4686 万行。

**主键**：`GraphID`（bigint） + `ExtraInformationTypeID`（bigint）

**外键**：3 条 ｜ `GraphExtraInformationID` → `ACDC.GraphExtraInformation.ID`；`GraphID` → `ACDC.GraphBase.ID`；`ExtraInformationTypeID` → `ACDC.ExtraInformationType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `GraphID` | bigint | 否 | PK | → `ACDC.GraphBase.ID` |
| 2 | `ExtraInformationTypeID` | bigint | 否 | PK | → `ACDC.ExtraInformationType.ID` |
| 3 | `GraphExtraInformationID` | bigint | 否 |  | → `ACDC.GraphExtraInformation.ID` |

#### `ACDC.GraphExtraParameterType`　｜　0 行（精确）　｜　7 列　｜　**空表**

**作用**：曲线附加参数类型字典。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `ParameterGroupingID` → `ACDC.ParameterGrouping.ID`；`SystemTypeID` → `ACDC.SystemType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `SystemTypeID` | bigint | 否 |  | → `ACDC.SystemType.ID` |
| 3 | `ParameterNumber` | bigint | 否 |  | 参数序号（系统内编号） |
| 4 | `ConversionRule` | varchar(30) | 是 |  | 单位换算规则（JSON） |
| 5 | `ShortDescription` | nvarchar(255) | 是 |  | 简称（界面显示） |
| 6 | `LanguageConstant` | nvarchar(255) | 是 |  | 多语言资源键（界面显示用，不含正文） |
| 7 | `ParameterGroupingID` | bigint | 是 |  | → `ACDC.ParameterGrouping.ID` |

#### `ACDC.MeasurementPoint`　｜　0 行（精确）　｜　6 列　｜　**空表**

**作用**：曲线上的标注测量点（Time / Torque / Angle 三坐标），只存少量特征点而非全曲线。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `GraphID` → `ACDC.GraphBase.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `GraphID` | bigint | 否 |  | 曲线 → GraphBase.ID（或 Graph.ID，以现场约束为准） |
| 3 | `Name` | nvarchar(100) | 是 |  | 测量点名称 |
| 4 | `Time` | real | 是 |  | 测量点时间坐标（s） |
| 5 | `Torque` | real | 是 |  | 测量点扭矩坐标（N·m） |
| 6 | `Angle` | real | 是 |  | 测量点角度坐标（°） |

#### `ACDC.UnBoundGraph`　｜　0 行（精确）　｜　8 列　｜　**空表**

**作用**：未绑定曲线（先入库、后与结果关联）。**文档已标注整表废弃，现场 0 行**，不要再使用。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `GraphTypeID` | bigint | 否 |  | 曲线类型 → ACDC.GraphType.ID |
| 3 | `SampleTime` | real | 否 |  | 采样间隔（秒） |
| 4 | `AngleOffset` | real | 否 |  | 角度零点偏移（原始值-偏移=0°） |
| 5 | `GraphValues` | image | 否 |  | 曲线数值（image 二进制数组，需按 GraphBase 系数换算） |
| 6 | `ResultTime` | datetime | 否 |  | — |
| 7 | `SequenceNumber` | bigint | 否 |  | 曲线序号 |
| 8 | `StringKey` | nvarchar(100) | 否 |  | — |

#### `ACDC.ResultToGraph`　｜　47,045,290 行（精确）　｜　2 列

**作用**：结果↔曲线连接表，4704 万行，联合主键 (ResultID, GraphID)。**4704 万 ÷ 2345 万 ≈ 2.0，说明每条结果平均挂 2 条曲线**（典型的扭矩-时间 + 扭矩-角度）。**关键坑：`GraphID` 的外键指向 `GraphBase.ID`，不是 `Graph.ID`**——两张曲线表的自增序列彼此独立，混用会取到完全错误的曲线。

**主键**：`ResultID`（bigint） + `GraphID`（bigint）

**外键**：2 条 ｜ `GraphID` → `ACDC.GraphBase.ID`；`ResultID` → `ACDC.Result.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ResultID` | bigint | 否 | PK | → `ACDC.Result.ID` |
| 2 | `GraphID` | bigint | 否 | PK | → `ACDC.GraphBase.ID` |

## 3.4 程序与限值（Program / ProgramParameter / SPC）

工艺参数层。**拧紧的上下限真正落在 `ProgramParameter`，一行 = 一种限值类型**，类型由 `ProgramParameterType` 解释（角度、扭矩、监控角等）。`SPCLimits` 是 SPC 控制限表（Xbar-R 的 LCL/UCL），`SPCAlarms` 是报警快照表——**两张表现场都是 0 行，即 SPC 控制图功能没有启用**。这一点和 `XbarRangeCoefficient` 有 24 行并存，说明系数表是随软件预置的，不代表功能已开。

#### `ACDC.Program`　｜　24,683 行（精确）　｜　15 列

**作用**：程序（拧紧配方）主表，24,683 行。存程序号、名称、版本、类型、是否隐藏。现场比文档多 3 列：`Active`（是否启用）、`DeletedDateTime`（软删除时间）、`Strategy`（拧紧策略，样例有 `turboTight`、`twoStage`、`rotateSpindle`）。程序名里常直接写工艺要求，如 `20±2Nm`、`90Nm+150deg`。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `OriginalProgramVersionID` → `ACDC.Program.ID`；`ProgramTypeID` → `ACDC.ProgramType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `OriginalProgramVersionID` | bigint | 是 |  | 原始程序版本 → Program.ID（程序改版时指向上一版） |
| 3 | `Number` | int | 否 |  | 程序号（控制器内编号，同一单元内唯一） |
| 4 | `Name` | nvarchar(50) | 否 |  | 程序名，工艺要求常直接写在名字里（如 20±2Nm、90Nm+150deg） |
| 5 | `ProgramDateTime` | datetime | 否 |  | 程序创建/版本时间 |
| 6 | `Comment` | nvarchar(255) | 是 |  | 程序备注 |
| 7 | `HasParameters` | bit | 否 |  | 是否有参数明细（1 表示 ProgramParameter 里有行） |
| 8 | `ProgramTypeID` | bigint | 否 |  | 程序类型 → ProgramType.ID（普通 / Job / Multistage） |
| 9 | `ProgramIdentifier` | nvarchar(255) | 是 |  | 程序全局标识（GUID 或控制器复合键） |
| 10 | `ProgramVersion` | nvarchar(50) | 是 |  | 程序版本号（PF6000 为 GUID，PF4000 为 Unix 时间戳） |
| 11 | `ChangedBy` | nvarchar(30) | 是 |  | 最后修改人（控制器侧账号） |
| 12 | `IsHidden` | bit | 是 |  | 是否在界面隐藏 |
| 13 | `Active` | bit | 是 |  | 是否启用（现场新增列） |
| 14 | `DeletedDateTime` | datetime | 是 |  | 软删除时间，非空表示已删除但仍留档（现场新增列） |
| 15 | `Strategy` | nvarchar(255) | 是 |  | 拧紧策略：turboTight / twoStage / rotateSpindle 等（现场新增列） |

#### `ACDC.ProgramType`　｜　8 行（精确）　｜　3 列

**作用**：程序类型字典，8 行（普通程序 / Job / Multistage 等）。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ShortDescription` | nvarchar(100) | 否 |  | 简称（界面显示） |
| 3 | `LanguageConstant` | varchar(100) | 否 |  | 多语言资源键（界面显示用，不含正文） |

#### `ACDC.ProgramParameter`　｜　130,297 行（精确）　｜　7 列

**作用**：**工艺限值表，13 万行，这是“上下限”真正落地的地方**。一行 = 一个程序的一种限值：`ParameterValue` 目标值、`LimitHigh` 上限、`LimitLow` 下限。具体是角度还是扭矩由 `ProgramParameterTypeID` 决定，不是列名。现场比文档多一列 `ProgramParameterUnitTypeID`（单位类型）。

**主键**：`ID`（bigint，自增）

**外键**：3 条 ｜ `ProgramID` → `ACDC.Program.ID`；`ProgramParameterTypeID` → `ACDC.ProgramParameterType.ID`；`ProgramParameterUnitTypeID` → `ACDC.ProgramParameterUnitType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ProgramID` | bigint | 否 |  | 程序 → Program.ID |
| 3 | `ProgramParameterTypeID` | bigint | 否 |  | 限值类型 → ProgramParameterType.ID；决定这一行是角度、扭矩还是监控角 |
| 4 | `ParameterValue` | float | 是 |  | 该类型的目标值（目标扭矩 / 目标角度） |
| 5 | `LimitHigh` | float | 是 |  | 上限（绝对值，不是公差） |
| 6 | `LimitLow` | float | 是 |  | 下限（绝对值，不是公差） |
| 7 | `ProgramParameterUnitTypeID` | bigint | 是 |  | 单位类型 → ProgramParameterUnitType.ID（现场新增列） |

#### `ACDC.ProgramParameterType`　｜　22 行（精确）　｜　6 列

**作用**：限值类型字典，22 行。`ShortDescription` 说明这种限值是什么（Angle/Torque 等），`LanguageConstantLimitLow/High` 是界面显示上下限标签用的多语言键。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 类型主键，被 ProgramParameter 引用 |
| 2 | `ShortDescription` | nvarchar(100) | 是 |  | 类型简称（Angle / Torque / Monitoring 等） |
| 3 | `Description` | nvarchar(250) | 是 |  | 类型说明 |
| 4 | `LanguageConstant` | nvarchar(100) | 是 |  | 类型名的多语言键 |
| 5 | `LanguageConstantLimitLow` | nvarchar(100) | 是 |  | 下限标签的多语言键 |
| 6 | `LanguageConstantLimitHigh` | nvarchar(100) | 是 |  | 上限标签的多语言键 |

#### `ACDC.ProgramParameterUnitType`　｜　19 行（精确）　｜　3 列

**作用**：限值单位类型字典，19 行（Nm / deg / % 等）。现场新增表，官方 8.13 文档里没有。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 自增主键 |
| 2 | `ShortDescription` | nvarchar(50) | 否 |  | 简称（界面显示） |
| 3 | `LanguageConstant` | nvarchar(50) | 是 |  | 多语言资源键（界面显示用，不含正文） |

#### `ACDC.ProgramData`　｜　21,047 行（精确）　｜　2 列

**作用**：程序完整配置的 JSON 兜底，21,047 行，1:1 于程序。固定列放不下的参数全在这里。

**主键**：`ProgramID`（bigint）

**外键**：1 条 ｜ `ProgramID` → `ACDC.Program.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ProgramID` | bigint | 否 | PK | → `ACDC.Program.ID` |
| 2 | `ProgramConfiguration` | nvarchar(MAX) | 是 |  | 程序完整配置（JSON） |

#### `ACDC.ProgramApproval`　｜　0 行（精确）　｜　8 列　｜　**空表**

**作用**：程序审批记录（谁在哪个单元批准了哪个程序版本）。**现场 0 行**，审批流程未启用。

**主键**：`ProgramVersion`（nvarchar(50)） + `ProgramIdentifier`（nvarchar(255)） + `UnitID`（bigint）

**外键**：2 条 ｜ `ProgramID` → `ACDC.Program.ID`；`UnitID` → `ACDC.Unit.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ProgramVersion` | nvarchar(50) | 否 | PK | 被审批的程序版本 |
| 2 | `ProgramIdentifier` | nvarchar(255) | 否 | PK | 程序标识 |
| 3 | `UnitID` | bigint | 否 | PK | 审批针对的控制器 → Unit.ID |
| 4 | `ApprovalType` | int | 否 |  | 审批类型（批准/驳回/撤销） |
| 5 | `ProgramID` | bigint | 是 |  | 程序 → Program.ID |
| 6 | `ChangedBy` | nvarchar(50) | 否 |  | 审批人 |
| 7 | `LastChanged` | datetime | 否 |  | 审批时间 |
| 8 | `Comment` | nvarchar(255) | 是 |  | 审批意见 |

#### `ACDC.ProgramChangedFlag`　｜　1 行（精确）　｜　3 列

**作用**：程序变更标记（1 行）。`ProgramChanged` + `AlertEnabled` 控制“程序被改动”是否告警。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ProgramChanged` | smallint | 否 |  | 程序是否已变更（触发告警） |
| 3 | `AlertEnabled` | bit | 否 |  | 是否启用变更告警 |

#### `ACDC.ProgramToMasterProgram`　｜　0 行（精确）　｜　5 列　｜　**空表**

**作用**：主程序↔子程序连接（PF4000 的 Multistage/Job 配置），含执行顺序与批量大小。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `ProgramID` → `ACDC.Program.ID`；`MasterProgramID` → `ACDC.Program.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `MasterProgramID` | bigint | 否 |  | 主程序 → Program.ID |
| 3 | `ProgramID` | bigint | 否 |  | 子程序 → Program.ID |
| 4 | `ExecutionOrder` | int | 否 |  | 在配置中的执行顺序 |
| 5 | `BatchSize` | int | 否 |  | 该程序应执行的次数 |

#### `ACDC.ProgramExtraParameterType`　｜　0 行（精确）　｜　7 列　｜　**空表**

**作用**：程序附加参数类型字典。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `ParameterGroupingID` → `ACDC.ParameterGrouping.ID`；`SystemTypeID` → `ACDC.SystemType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `SystemTypeID` | bigint | 否 |  | → `ACDC.SystemType.ID` |
| 3 | `ParameterNumber` | bigint | 否 |  | 参数序号（系统内编号） |
| 4 | `ConversionRule` | varchar(30) | 是 |  | 单位换算规则（JSON） |
| 5 | `ShortDescription` | nvarchar(255) | 是 |  | 简称（界面显示） |
| 6 | `LanguageConstant` | nvarchar(255) | 是 |  | 多语言资源键（界面显示用，不含正文） |
| 7 | `ParameterGroupingID` | bigint | 是 |  | → `ACDC.ParameterGrouping.ID` |

#### `ACDC.ProgramExtraParamTypeLookup`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：程序附加参数值翻译表。**现场 0 行**。

**主键**：`ProgramExtraParameterTypeID`（bigint） + `ItemValue`（int）

**外键**：1 条 ｜ `ProgramExtraParameterTypeID` → `ACDC.ProgramExtraParameterType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ProgramExtraParameterTypeID` | bigint | 否 | PK | → `ACDC.ProgramExtraParameterType.ID` |
| 2 | `ItemValue` | int | 否 | PK | 参数值 |
| 3 | `LanguageConstant` | nvarchar(255) | 是 |  | 多语言资源键（界面显示用，不含正文） |

#### `ACDC.ReferenceGraph`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：程序关联的参考曲线（比对基准）。**现场 0 行**，参考曲线比对未启用。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `ProgramID` → `ACDC.Program.ID`；`ResultID` → `ACDC.Result.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ProgramID` | bigint | 否 |  | 程序 → Program.ID |
| 3 | `GraphInformation` | nvarchar(MAX) | 是 |  | 参考曲线数据（JSON/二进制） |
| 4 | `ResultID` | bigint | 是 |  | 参考结果 → Result.ID（该曲线来源于哪条结果） |

#### `ACDC.SPCLimits`　｜　0 行（精确）　｜　18 列　｜　**空表**

**作用**：**SPC 控制限表（Xbar-R），18 列。这是“SPC 上下限”的权威落点**：扭矩/角度各有 Xbar 与 Range 的 LCL/UCL 共 8 个限值，另有 `GroupSize` 子组大小、`SamplesUsed` 样本数、`InheritLimits` 是否继承、4 个 CheckFlag 是否启用该项判定。**现场 0 行 → SPC 控制图未配置、未启用**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `ProgramID` → `ACDC.Program.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ProgramID` | bigint | 否 |  | 程序 → Program.ID；控制限按程序配置 |
| 3 | `TorqueXBarLCL` | float | 是 |  | 扭矩 Xbar 控制下限（LCL） |
| 4 | `TorqueXBarUCL` | float | 是 |  | 扭矩 Xbar 控制上限（UCL） |
| 5 | `TorqueRangeLCL` | float | 是 |  | 扭矩极差 R 控制下限 |
| 6 | `TorqueRangeUCL` | float | 是 |  | 扭矩极差 R 控制上限 |
| 7 | `AngleXBarLCL` | float | 是 |  | 角度 Xbar 控制下限 |
| 8 | `AngleXBarUCL` | float | 是 |  | 角度 Xbar 控制上限 |
| 9 | `AngleRangeLCL` | float | 是 |  | 角度极差 R 控制下限 |
| 10 | `AngleRangeUCL` | float | 是 |  | 角度极差 R 控制上限 |
| 11 | `SamplesUsed` | int | 是 |  | 计算控制限所用的历史样本数 |
| 12 | `GroupSize` | int | 是 |  | 子组大小（Xbar-R 每组样本数，n 决定 A2/D3/D4 系数） |
| 13 | `InheritLimits` | bit | 否 |  | 是否继承上级（单元/产线）控制限 |
| 14 | `TorqueXBarCheckFlag` | int | 否 |  | 是否启用扭矩 Xbar 判异 |
| 15 | `TorqueRangeCheckFlag` | int | 否 |  | 是否启用扭矩极差判异 |
| 16 | `AngleXBarCheckFlag` | int | 否 |  | 是否启用角度 Xbar 判异 |
| 17 | `AngleRangeCheckFlag` | int | 否 |  | 是否启用角度极差判异 |
| 18 | `UpdatedDateTime` | datetime | 否 |  | 控制限最后更新时间 |

#### `ACDC.SPCAlarms`　｜　0 行（精确）　｜　11 列　｜　**空表**

**作用**：SPC 报警快照表，11 列：记录触发报警时的 Xbar/Range 均值、平均次数、最后结果 ID。**现场 0 行**，与 `SPCLimits` 空表互相印证。

**主键**：`ID`（bigint，自增）

**外键**：3 条 ｜ `PositionID` → `ACDC.Position.ID`；`ProgramID` → `ACDC.Program.ID`；`UnitID` → `ACDC.Unit.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `UnitToProgramID` | bigint | 是 |  | 单元-程序授权 → UnitToProgram.ID（控制图按授权配置） |
| 3 | `PositionID` | bigint | 否 |  | 位置 → Position.ID |
| 4 | `LastResultID` | bigint | 否 |  | 触发报警的最后一条结果 → Result.ID |
| 5 | `TorqueXBarAverage` | float | 否 |  | 扭矩 Xbar 当前均值 |
| 6 | `AngleXBarAverage` | float | 否 |  | 角度 Xbar 当前均值 |
| 7 | `TorqueRangeAverage` | float | 否 |  | 扭矩极差 R 当前均值 |
| 8 | `AngleRangeAverage` | float | 否 |  | 角度极差 R 当前均值 |
| 9 | `AverageCount` | bigint | 否 |  | 参与均值计算的样本数 |
| 10 | `UnitID` | bigint | 否 |  | 控制器 → Unit.ID |
| 11 | `ProgramID` | bigint | 否 |  | 程序 → Program.ID |

#### `ACDC.ParameterGrouping`　｜　53 行（精确）　｜　3 列

**作用**：参数分组字典，53 行。把工艺参数按界面分组（如“拧紧”“角度”“监控”）。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 自增主键 |
| 2 | `GroupIndex` | int | 否 |  | 分组索引 |
| 3 | `LanguageConstant` | nvarchar(250) | 否 |  | 多语言资源键（界面显示用，不含正文） |

#### `ACDC.ParameterSubGrouping`　｜　42 行（精确）　｜　3 列

**作用**：参数子分组，42 行。现场新增，官方文档无此表。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 自增主键 |
| 2 | `SubGroupIndex` | int | 否 |  | — |
| 3 | `LanguageConstant` | nvarchar(250) | 否 |  | 多语言资源键（界面显示用，不含正文） |

#### `ACDC.ExtraParameterType`　｜　3,316 行（精确）　｜　12 列

**作用**：扩展参数类型字典，3316 行（12 列，比文档多 1 列）。按系统类型定义可扩展的工艺参数。

**主键**：`ID`（bigint，自增）

**外键**：4 条 ｜ `EntityTypeID` → `ACDC.EntityType.ID`；`ParameterGroupingID` → `ACDC.ParameterGrouping.ID`；`SystemTypeID` → `ACDC.SystemType.ID`；`ParameterSubGroupingID` → `ACDC.ParameterSubGrouping.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `EntityTypeID` | bigint | 否 |  | 实体类型 → ACDC.EntityType.ID |
| 3 | `SystemTypeID` | bigint | 否 |  | → `ACDC.SystemType.ID` |
| 4 | `ParameterIdentity` | nvarchar(255) | 否 |  | 参数标识 |
| 5 | `ParameterNumber` | bigint | 是 |  | 参数序号（系统内编号） |
| 6 | `ParameterName` | nvarchar(255) | 是 |  | 参数名 |
| 7 | `ConversionRule` | varchar(30) | 是 |  | 单位换算规则（JSON） |
| 8 | `ShortDescription` | nvarchar(255) | 是 |  | 简称（界面显示） |
| 9 | `LanguageConstant` | nvarchar(255) | 是 |  | 多语言资源键（界面显示用，不含正文） |
| 10 | `ParameterGroupingID` | bigint | 是 |  | → `ACDC.ParameterGrouping.ID` |
| 11 | `SortOrder` | bigint | 是 |  | 排序号 |
| 12 | `ParameterSubGroupingID` | bigint | 是 |  | → `ACDC.ParameterSubGrouping.ID` |

#### `ACDC.ExtraParameterTypeLookup`　｜　480 行（精确）　｜　4 列

**作用**：扩展参数值→多语言键翻译表，480 行。

**主键**：`ExtraParameterTypeID`（bigint） + `ItemValue`（int） + `ItemValueString`（nvarchar(255)）

**外键**：1 条 ｜ `ExtraParameterTypeID` → `ACDC.ExtraParameterType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ExtraParameterTypeID` | bigint | 否 | PK | → `ACDC.ExtraParameterType.ID` |
| 2 | `ItemValue` | int | 否 | PK | 参数值 |
| 3 | `LanguageConstant` | nvarchar(255) | 是 |  | 多语言资源键（界面显示用，不含正文） |
| 4 | `ItemValueString` | nvarchar(255) | 否 | PK | 参数值（文本） |

## 3.5 单元与控制器（Unit）

控制器（拧紧机/站点）的注册表。现场 `Unit` 有 1046 行、16 列，比官方文档多 `Active`、`PlacementOrder`、`UnitGUID`、`ControllerType` 四列。`ControllerType` 直接标出控制器代际（样例含 `PF6000`、`PF8`），是判断现场有没有新一代 Power Focus 8 接入的最快方式。`UnitChangeLog` 有 9337 行，说明「单元改名/改 IP/改版本」是有审计留痕的。

#### `ACDC.Unit`　｜　1,046 行（精确）　｜　16 列

**作用**：控制器/站点注册表，1046 行，16 列。`Identifier` 是全局唯一键（GUID-单元名 拼接），`UnitGUID` 是控制器硬件 GUID，`ControllerType` 标代际（PF6000 / PF8），`IPAddress` 是采集地址，`UnitSWVersion` 是控制器固件版本，`Active` 表示是否在线启用。

**主键**：`ID`（bigint，自增）

**外键**：3 条 ｜ `MasterUnitID` → `ACDC.Unit.ID`；`OriginalUnitVersionID` → `ACDC.Unit.ID`；`SystemTypeID` → `ACDC.SystemType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `SystemTypeID` | bigint | 否 |  | 系统类型 → SystemType.ID（PF4000/PF6000/PF8/OpenProtocol 等） |
| 3 | `Name` | nvarchar(50) | 是 |  | 单元显示名（现场样例 RA-05R、DR_21R、T1-16-L1，命名规则承载产线/工位信息） |
| 4 | `Identifier` | nvarchar(100) | 否 |  | 单元全局标识（GUID-单元名 拼接，唯一） |
| 5 | `OriginalUnitVersionID` | bigint | 是 |  | 原始单元版本 → Unit.ID（改配置时指向上一版） |
| 6 | `Created` | datetime | 否 |  | 单元首次注册时间 |
| 7 | `MasterUnitID` | bigint | 是 |  | 主单元 → Unit.ID（多主轴从属时用） |
| 8 | `IsMaster` | bit | 否 |  | 是否主单元 |
| 9 | `Comment` | nvarchar(255) | 是 |  | 备注 |
| 10 | `UnitIdentifier` | nvarchar(255) | 是 |  | 单元 GUID 部分（Identifier 的前半段） |
| 11 | `IPAddress` | nvarchar(50) | 是 |  | 控制器 IP（采集连接地址） |
| 12 | `UnitSWVersion` | nvarchar(50) | 是 |  | 控制器固件版本（形如 PF6_R_3.10.15.22239_2025-02-07） |
| 14 | `Active` | bit | 是 |  | 是否在线启用（现场新增列） |
| 15 | `PlacementOrder` | int | 是 |  | 界面摆放顺序（现场新增列） |
| 16 | `UnitGUID` | uniqueidentifier | 是 |  | 控制器硬件 GUID（现场新增列） |
| 17 | `ControllerType` | nvarchar(50) | 是 |  | 控制器代际：PF6000 / PF8（现场新增列，判断新老设备最快的字段） |

#### `ACDC.UnitChangeLog`　｜　9,337 行（精确）　｜　20 列

**作用**：单元变更审计，9337 行，20 列。带 `ValidFromDateTime`/`ValidUntilDateTime` 的**双时态**记录，每次改名、改 IP、改固件版本都追加一行旧值。`LogInfo` 说明变更原因。**这是还原「某天这台控制器是什么版本」的唯一途径**——`Unit` 表本身只存当前值。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ValidFromDateTime` | datetime | 否 |  | 该版本配置的生效时间 |
| 3 | `ValidUntilDateTime` | datetime | 否 |  | 该版本配置的失效时间（双时态闭环） |
| 4 | `UnitID` | bigint | 否 |  | 单元 → Unit.ID |
| 5 | `SystemTypeID` | bigint | 是 |  | SystemType 标识（无显式外键约束） |
| 6 | `Name` | nvarchar(50) | 是 |  | 名称 |
| 7 | `Identifier` | nvarchar(100) | 是 |  | 业务标识符 |
| 8 | `OriginalUnitVersionID` | bigint | 是 |  | 原始单元版本 → ACDC.Unit.ID |
| 9 | `Created` | datetime | 是 |  | 创建时间 |
| 10 | `MasterUnitID` | bigint | 是 |  | 主单元 → ACDC.Unit.ID |
| 11 | `IsMaster` | bit | 是 |  | 是否主单元 |
| 12 | `Comment` | nvarchar(255) | 是 |  | 备注 |
| 13 | `UnitIdentifier` | nvarchar(255) | 是 |  | 单元标识（GUID 部分） |
| 14 | `LogInfo` | nvarchar(255) | 是 |  | 变更原因说明（现场新增列） |
| 15 | `IPAddress` | nvarchar(50) | 是 |  | IP 地址 |
| 16 | `UnitSWVersion` | nvarchar(50) | 是 |  | 当时的固件版本；追溯某天控制器版本靠这一列 |
| 17 | `Active` | bit | 是 |  | 是否启用/在线 |
| 18 | `PlacementOrder` | int | 是 |  | 摆放顺序 |
| 19 | `UnitGUID` | uniqueidentifier | 是 |  | 控制器硬件 GUID |
| 20 | `ControllerType` | nvarchar(50) | 是 |  | 控制器代际（PF6000/PF8） |

#### `ACDC.UnitToProgram`　｜　34,241 行（精确）　｜　7 列

**作用**：单元↔程序授权关系，34,241 行。记录哪个程序被下发到哪个单元、下发时间、是否批准、是否安全关键。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `ProgramID` → `ACDC.Program.ID`；`UnitID` → `ACDC.Unit.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `UnitID` | bigint | 否 |  | → `ACDC.Unit.ID` |
| 3 | `ProgramID` | bigint | 否 |  | → `ACDC.Program.ID` |
| 4 | `UploadDateTime` | datetime | 否 |  | 时间 |
| 5 | `Approved` | smallint | 否 |  | 审批状态（-1 未审批） |
| 6 | `Comment` | nvarchar(255) | 是 |  | 备注 |
| 7 | `SafetyCritical` | smallint | 否 |  | 是否安全关键程序 |

#### `ACDC.UnitReporting`　｜　984 行（精确）　｜　5 列

**作用**：单元上报水位，984 行，1:1 于单元。四个时间戳分别记录：最后事件上报、最后结果上报、最后一次被判定为「不上报」、最后一次被判定为「疑似不上报」。用于产线停机/断线监测。

**主键**：`UnitID`（bigint）

**外键**：1 条 ｜ `UnitID` → `ACDC.Unit.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `UnitID` | bigint | 否 | PK | → `ACDC.Unit.ID` |
| 2 | `LatestEventReported` | datetime | 是 |  | 最后上报事件时间 |
| 3 | `LatestResultReported` | datetime | 是 |  | 最后上报结果时间 |
| 4 | `LatestReportedAsNonReporting` | datetime | 是 |  | 最后被判定未上报的时间 |
| 5 | `LatestReportedAsSuNonReporting` | datetime | 是 |  | 最后被判定疑似未上报的时间 |

#### `ACDC.UnitLink`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：单元可视化合并链接（Web 界面把多台控制器合并成一个展示单元）。**现场 0 行**。

**主键**：`UnitID`（bigint）

**外键**：2 条 ｜ `UnitID` → `ACDC.Unit.ID`；`UnitIDForNaming` → `ACDC.Unit.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `UnitID` | bigint | 否 | PK | → `ACDC.Unit.ID` |
| 2 | `UnitIDForNaming` | bigint | 否 |  | 用于命名的单元 → ACDC.Unit.ID |

#### `ACDC.UnitExtraInformation`　｜　810 行（精确）　｜　2 列

**作用**：单元附加信息正文（JSON），810 行。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Information` | nvarchar(MAX) | 否 |  | 单元附加信息 JSON |

#### `ACDC.UnitToUnitExtraInformation`　｜　810 行（精确）　｜　3 列

**作用**：单元↔附加信息连接表，810 行。

**主键**：`UnitID`（bigint） + `ExtraInformationTypeID`（bigint）

**外键**：3 条 ｜ `ExtraInformationTypeID` → `ACDC.ExtraInformationType.ID`；`UnitID` → `ACDC.Unit.ID`；`UnitExtraInformationID` → `ACDC.UnitExtraInformation.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `UnitID` | bigint | 否 | PK | → `ACDC.Unit.ID` |
| 2 | `ExtraInformationTypeID` | bigint | 否 | PK | → `ACDC.ExtraInformationType.ID` |
| 3 | `UnitExtraInformationID` | bigint | 否 |  | 单元附加信息 → ACDC.UnitExtraInformation.ID |

#### `ACDC.UnitPart`　｜　12 行（精确）　｜　5 列

**作用**：单元部件（控制器内的模块：总线网关、电源、IO 板等），12 行。`PartData` 是 JSON 属性（IP、子网掩码等）。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `UnitPartTypeID` → `ACDC.UnitPartType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Identifier` | nvarchar(100) | 否 |  | 业务标识符 |
| 3 | `UnitPartTypeID` | bigint | 否 |  | → `ACDC.UnitPartType.ID` |
| 4 | `Created` | datetime | 否 |  | 创建时间 |
| 5 | `PartData` | nvarchar(MAX) | 是 |  | 部件属性（JSON） |

#### `ACDC.UnitToUnitPart`　｜　13 行（精确）　｜　5 列

**作用**：单元↔部件安装关系，13 行，带生效/失效时间。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `UnitID` → `ACDC.Unit.ID`；`UnitPartID` → `ACDC.UnitPart.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `UnitID` | bigint | 否 |  | → `ACDC.Unit.ID` |
| 3 | `UnitPartID` | bigint | 否 |  | → `ACDC.UnitPart.ID` |
| 4 | `ValidFromDateTime` | datetime | 否 |  | 生效时间 |
| 5 | `ValidTillDateTime` | datetime | 是 |  | 失效时间 |

#### `ACDC.UnitPartType`　｜　4 行（精确）　｜　3 列

**作用**：单元部件类型字典，4 行。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 自增主键 |
| 2 | `ShortDescription` | nvarchar(100) | 否 |  | 简称（界面显示） |
| 3 | `LanguageConstant` | nvarchar(100) | 否 |  | 多语言资源键（界面显示用，不含正文） |

#### `ACDC.UnitToHistory`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：单元↔历史快照连接。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `HistoryID` → `ACDC.History.ID`；`UnitID` → `ACDC.Unit.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `UnitID` | bigint | 否 |  | → `ACDC.Unit.ID` |
| 3 | `HistoryID` | bigint | 否 |  | → `ACDC.History.ID` |

#### `ACDC.UnitToMasterUnit`　｜　0 行（精确）　｜　6 列　｜　**空表**

**作用**：单元↔主单元（多主轴从属关系），带生效/失效时间与排序。**现场 0 行**——多主轴主从配置未使用。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `MasterUnitID` → `ACDC.Unit.ID`；`UnitID` → `ACDC.Unit.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `MasterUnitID` | bigint | 否 |  | 主单元 → ACDC.Unit.ID |
| 3 | `UnitID` | bigint | 否 |  | → `ACDC.Unit.ID` |
| 4 | `ValidFromDateTime` | datetime | 否 |  | 生效时间 |
| 5 | `ValidTillDateTime` | datetime | 是 |  | 失效时间 |
| 6 | `PlacementOrder` | int | 否 |  | 摆放顺序 |

#### `ACDC.SystemType`　｜　41 行（精确）　｜　6 列

**作用**：系统类型字典，41 行，6 列（比文档多 3 列）。定义控制器族（PF4000/PF6000/PF8/PowerMACS/OpenProtocol 等），是 `EventCode`、`ResultValueType`、`Program` 等表按系统类型分化的根。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 自增主键 |
| 2 | `ShortDescription` | nvarchar(100) | 是 |  | 简称（界面显示） |
| 3 | `LanguageConstant` | nvarchar(100) | 是 |  | 多语言资源键（界面显示用，不含正文） |
| 4 | `JoiningTechnology` | nvarchar(100) | 是 |  | 连接工艺（拧紧/压装/加注/铆接等） |
| 5 | `ManufacturerName` | nvarchar(100) | 是 |  | 制造商名 |
| 6 | `ManufacturerUri` | nvarchar(100) | 是 |  | 制造商 URI（设备标识） |

#### `ACDC.ControllerBase`　｜　0 行（精确）　｜　10 列　｜　**空表**

**作用**：控制器基础信息缓存（IP、端口、状态码、支持的报文版本、用户名密码）。**现场 0 行**，采集服务改为直连单元表。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `SystemTypeId` → `ACDC.SystemType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `IPAddress` | nvarchar(50) | 否 |  | 控制器 IP |
| 3 | `Port` | nvarchar(50) | 否 |  | 通信端口 |
| 4 | `StatusCode` | smallint | 否 |  | 连接状态码 |
| 5 | `SupportedResultRevision` | nvarchar(50) | 是 |  | 支持的结果报文版本号 |
| 7 | `SystemTypeId` | bigint | 是 |  | 系统类型 → SystemType.ID |
| 8 | `Identifier` | nvarchar(100) | 是 |  | 控制器标识 |
| 9 | `SoftwareVersion` | nvarchar(50) | 是 |  | 控制器软件版本 |
| 10 | `Username` | nvarchar(255) | 是 |  | 连接用户名 |
| 11 | `Password` | nvarchar(255) | 是 |  | 连接密码（明文或加密，视版本） |

## 3.6 工具与部件（Tool）

拧紧枪主数据。`Tool` 553 行、29 列（比文档多 `Sealing`、`Temperature`、`ToolGUID`）。型号分布集中在 ETV STB34/STB64（约 15–50 Nm 级）与 ETV-ST101（270–600 Nm 级）、ITB 系列（弯头枪），符合汽车总装/发动机线的典型配置。`ToolToUnit` 1222 行带 `ValidFromDateTime`/`ValidTillDateTime`，是「哪把枪在哪台控制器上干了多长时间」的唯一时间线。

#### `ACDC.Tool`　｜　553 行（精确）　｜　29 列

**作用**：工具（拧紧枪）主数据，553 行，29 列。`Identifier` 是业务键（形如 `8433 2082 81-C6600859`），`SerialNumber` 是硬件序列号（`C6600859`），`MaxTorque` 是铭牌最大扭矩，`GearRatio`/`NormalisationValue`/`CalibrationValue` 是测量链换算与标定参数，`TighteningCount` 是累计拧紧次数。现场多 `Sealing`、`Temperature`、`ToolGUID` 三列。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `ToolTypeID` → `ACDC.ToolType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Identifier` | nvarchar(50) | 否 |  | 工具业务标识（样例 8433 2082 81-C6600859，物料号-序列号拼接） |
| 3 | `CustomField` | nvarchar(255) | 是 |  | 自定义字段，可挂资产编号/成本中心 |
| 4 | `ModelType` | nvarchar(50) | 是 |  | 型号（ETV-ST101-450-20、ITB-A61-30-10 等） |
| 5 | `SerialNumber` | nvarchar(50) | 是 |  | 硬件序列号（样例 C6600859）；全库唯一有此字段的表就是这张 |
| 6 | `TighteningCount` | int | 是 |  | 累计拧紧次数（控制器上报的精确值） |
| 7 | `ServiceDate` | datetime | 是 |  | 上次保养日期 |
| 8 | `CalibrationDate` | datetime | 是 |  | 上次标定日期；结果超差时先查这一列是否过期 |
| 9 | `LatestUpdatedDate` | datetime | 是 |  | 本行记录最后更新时间（不是最后一次拧紧时间） |
| 10 | `ToolTypeID` | smallint | 是 |  | 工具类型 → ToolType.ID |
| 11 | `IsManual` | bit | 是 |  | 是否手动工具 |
| 12 | `ApplicationSWVersion` | nvarchar(50) | 是 |  | 应用软件版本 |
| 13 | `BootSWVersion` | nvarchar(50) | 是 |  | 引导程序版本 |
| 14 | `TighteningCountSinceService` | int | 是 |  | 自上次保养以来拧紧次数 |
| 15 | `PreviousIdentifier` | nvarchar(50) | 是 |  | 改名前的标识（改名留痕） |
| 16 | `NormalisationValue` | float | 是 |  | 归一化系数，把实测值折算到标准额定扭矩 |
| 17 | `CalibrationValue` | float | 是 |  | 标定值（标定台实测偏差） |
| 18 | `GearRatio` | float | 是 |  | 齿轮传动比，电机侧→输出轴换算 |
| 19 | `MaxTorque` | float | 是 |  | 铭牌最大扭矩（N·m）；能力上限，不是判定阈值 |
| 20 | `FullSpeed` | float | 是 |  | 最高转速（rpm） |
| 21 | `ServiceInterval` | int | 是 |  | 保养间隔（拧多少次后保养） |
| 22 | `MotorSize` | int | 是 |  | 电机规格代码 |
| 23 | `ProductionDate` | datetime | 是 |  | 生产日期 |
| 24 | `OrderingNumber` | nvarchar(50) | 是 |  | 订货号（物料编码） |
| 25 | `TighteningCountEst` | int | 是 |  | 估计累计拧紧次数（控制器不上报精确值时使用） |
| 26 | `TighteningCountSinceServiceEst` | int | 是 |  | 估计的自上次保养以来次数 |
| 27 | `Sealing` | nvarchar(100) | 是 |  | 密封等级（现场新增列） |
| 28 | `Temperature` | nvarchar(100) | 是 |  | 工作温度参数（现场新增列） |
| 29 | `ToolGUID` | nvarchar(50) | 是 |  | 工具 GUID（现场新增列，替代旧 ToolID 体系） |

#### `ACDC.ToolType`　｜　41 行（精确）　｜　9 列

**作用**：工具类型字典，41 行，9 列（比文档多 6 列）。样例 `ToolTypeID` 分布 10/2/34 占多数，对应电枪、弯头枪、气枪等。

**主键**：`ID`（smallint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | smallint | 否 | PK | 自增主键 |
| 2 | `ShortDescription` | nvarchar(100) | 是 |  | 简称（界面显示） |
| 3 | `LanguageConstant` | nvarchar(100) | 是 |  | 多语言资源键（界面显示用，不含正文） |
| 4 | `ManufacturerUri` | nvarchar(100) | 是 |  | 制造商 URI |
| 5 | `Manufacturer` | nvarchar(100) | 是 |  | 制造商 |
| 6 | `DesignType` | int | 是 |  | 结构型式（直式/弯头/枪式） |
| 7 | `DriveMethod` | int | 是 |  | 驱动方式（电动/气动/手动） |
| 8 | `DriveType` | int | 是 |  | 驱动类型细节 |
| 9 | `Type` | int | 是 |  | 类型补充描述 |

#### `ACDC.ToolData`　｜　474 行（精确）　｜　2 列

**作用**：工具扩展信息（JSON），474 行，1:1 于工具。官方文档 2.6 节称此表为 `ToolExtraInformation`，实际库中表名是 `ToolData`——文档与实现的已知偏差。

**主键**：`ToolID`（bigint）

**外键**：1 条 ｜ `ToolID` → `ACDC.Tool.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ToolID` | bigint | 否 | PK | → `ACDC.Tool.ID` |
| 2 | `ToolInformation` | nvarchar(MAX) | 是 |  | 工具扩展信息 JSON |

#### `ACDC.ToolToUnit`　｜　1,222 行（精确）　｜　8 列

**作用**：工具↔单元安装关系，1222 行，8 列。**带 `ValidFromDateTime` 与 `ValidTillDateTime` 双时间**，`ResultID`/`ResultDateTime` 是建立该绑定时的锚点结果。换枪追溯必须用这张表的时间区间，不能只看 `Tool`。

**主键**：`ID`（bigint，自增）

**外键**：4 条 ｜ `PositionID` → `ACDC.Position.ID`；`ResultID` → `ACDC.Result.ID`；`ToolID` → `ACDC.Tool.ID`；`UnitID` → `ACDC.Unit.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ToolID` | bigint | 否 |  | 工具 → Tool.ID |
| 3 | `UnitID` | bigint | 否 |  | 控制器 → Unit.ID |
| 4 | `ValidFromDateTime` | datetime | 否 |  | 绑定生效时间 |
| 5 | `ResultID` | bigint | 是 |  | 建立绑定时的锚点结果 → Result.ID |
| 6 | `ResultDateTime` | datetime | 否 |  | 锚点结果时间 |
| 7 | `PositionID` | bigint | 否 |  | 安装位置 → Position.ID |
| 8 | `ValidTillDateTime` | datetime | 是 |  | 绑定失效时间（换枪时闭合，现场新增列） |

#### `ACDC.ToolPart`　｜　0 行（精确）　｜　8 列　｜　**空表**

**作用**：工具备件/子部件（套筒、批头、电缆），`PartData` 存 JSON。**现场 0 行**，备件管理未启用。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `ToolPartTypeID` → `ACDC.ToolPartType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Identifier` | nvarchar(100) | 否 |  | 业务标识符 |
| 4 | `ToolPartTypeID` | bigint | 否 |  | 工具部件类型 → ACDC.ToolPartType.ID |
| 5 | `Created` | datetime | 否 |  | 创建时间 |
| 6 | `PartData` | nvarchar(MAX) | 是 |  | 部件属性（JSON） |
| 7 | `SerialNumber` | nvarchar(100) | 是 |  | 硬件序列号 |
| 8 | `OrderingNumber` | nvarchar(100) | 是 |  | 订货号（物料编码） |
| 9 | `ModelType` | nvarchar(100) | 是 |  | 型号 |

#### `ACDC.ToolPartType`　｜　5 行（精确）　｜　3 列

**作用**：工具部件类型字典，5 行。**部件表为空**，字典随软件预置。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 自增主键 |
| 2 | `ShortDescription` | nvarchar(100) | 否 |  | 简称（界面显示） |
| 3 | `LanguageConstant` | nvarchar(100) | 否 |  | 多语言资源键（界面显示用，不含正文） |

#### `ACDC.ToolToToolPart`　｜　0 行（精确）　｜　6 列　｜　**空表**

**作用**：工具↔部件安装关系，带生效/失效时间与安装顺序。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `ToolID` → `ACDC.Tool.ID`；`ToolPartID` → `ACDC.ToolPart.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ToolID` | bigint | 否 |  | → `ACDC.Tool.ID` |
| 3 | `ToolPartID` | bigint | 否 |  | 工具部件 → ACDC.ToolPart.ID |
| 4 | `ValidFromDateTime` | datetime | 否 |  | 生效时间 |
| 5 | `ValidTillDateTime` | datetime | 是 |  | 失效时间 |
| 6 | `PlacementOrder` | int | 否 |  | 摆放顺序 |

#### `ACDC.ToolMaintenance`　｜　0 行（精确）　｜　7 列　｜　**空表**

**作用**：工具保养计划（触发方式、预警间隔、故障间隔、上次保养日期、事件计数）。**现场 0 行**，保养计划未配置。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `MaintenanceType` | nvarchar(255) | 否 |  | 维护类型（清理/归档/迁移） |
| 3 | `MaintenanceTrigger` | nvarchar(255) | 是 |  | 保养触发方式（按次数/按时间） |
| 4 | `WarningInterval` | int | 是 |  | 预警间隔（提前多少触发提醒） |
| 5 | `ErrorInterval` | int | 是 |  | 故障间隔 |
| 6 | `MaintenanceDate` | datetime | 是 |  | 保养日期 |
| 7 | `EventCount` | int | 是 |  | 事件计数（保养触发依据） |

#### `ACDC.ToolToToolMaintenance`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：工具↔保养计划连接。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `ToolID` → `ACDC.Tool.ID`；`ToolMaintenanceID` → `ACDC.ToolMaintenance.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ToolID` | bigint | 否 |  | → `ACDC.Tool.ID` |
| 3 | `ToolMaintenanceID` | bigint | 否 |  | 保养计划 → ACDC.ToolMaintenance.ID |

#### `ACDC.ToolPartToHistory`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：工具部件↔历史快照。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `HistoryID` → `ACDC.History.ID`；`ToolPartID` → `ACDC.ToolPart.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ToolPartID` | bigint | 否 |  | 工具部件 → ACDC.ToolPart.ID |
| 3 | `HistoryID` | bigint | 否 |  | → `ACDC.History.ID` |

#### `ACDC.ToolToHistory`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：工具↔历史快照。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `HistoryID` → `ACDC.History.ID`；`ToolID` → `ACDC.Tool.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ToolID` | bigint | 否 |  | → `ACDC.Tool.ID` |
| 3 | `HistoryID` | bigint | 否 |  | → `ACDC.History.ID` |

#### `ACDC.ToolExtraParameterType`　｜　0 行（精确）　｜　7 列　｜　**空表**

**作用**：工具附加参数类型字典。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `ParameterGroupingID` → `ACDC.ParameterGrouping.ID`；`SystemTypeID` → `ACDC.SystemType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `SystemTypeID` | bigint | 否 |  | → `ACDC.SystemType.ID` |
| 3 | `ParameterNumber` | bigint | 否 |  | 参数序号（系统内编号） |
| 4 | `ConversionRule` | varchar(30) | 是 |  | 单位换算规则（JSON） |
| 5 | `ShortDescription` | nvarchar(255) | 是 |  | 简称（界面显示） |
| 6 | `LanguageConstant` | nvarchar(255) | 是 |  | 多语言资源键（界面显示用，不含正文） |
| 7 | `ParameterGroupingID` | bigint | 是 |  | → `ACDC.ParameterGrouping.ID` |

## 3.7 事件与报警（Event）

事件是控制器的「黑匣子」：1066 万条事件，全部由控制器主动上送，含报警、状态变化、程序切换。`EventCode` 5053 行是事件字典，靠 `AlarmCode` + `SystemTypeID` 定位，`EventLevel` 区分信息/警告/故障。**注意：现场 `EventParameterFloat/Int/String` 三张参数表都是 0 行**，事件参数实际以 JSON 走 `EventExtraInformation`（1066 万行）。

#### `ACDC.Event`　｜　10,662,063 行（精确）　｜　8 列

**作用**：事件主表，1066 万行，8 列。`EventSequenceNumber` 是**单元内单调递增序号**，用于断线续传去重；`EventDateTime` 是控制器时间，`EventInsertDateTime` 是入库时间（两者差值即采集延迟）；`Acknowledge` 是确认状态；`EventGUID` 是控制器侧唯一 ID，防重。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `EventCodeID` → `ACDC.EventCode.ID`；`UnitID` → `ACDC.Unit.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `UnitID` | bigint | 否 |  | 控制器 → Unit.ID |
| 3 | `EventSequenceNumber` | bigint | 否 |  | 事件序号，单元内单调递增，断线续传去重游标 |
| 4 | `EventDateTime` | datetime | 否 |  | 事件发生时间（控制器侧） |
| 5 | `EventInsertDateTime` | datetime | 否 |  | 事件入库时间；差值即采集延迟 |
| 6 | `Acknowledge` | int | 否 |  | 确认状态（0 未确认） |
| 7 | `EventCodeID` | bigint | 否 |  | 事件代码 → EventCode.ID |
| 9 | `EventGUID` | uniqueidentifier | 是 |  | 事件 GUID（控制器侧唯一，防重复入库；现场新增列） |

#### `ACDC.EventCode`　｜　5,053 行（精确）　｜　8 列

**作用**：事件代码字典，5053 行，8 列。`AlarmCode` + `SystemTypeID` 唯一确定一个事件；`DefaultText` 是英文默认文本，`LanguageConstant` 是多语言键；`EventTypeID`/`EventLevelID`/`CategoryID` 三级分类。

**主键**：`ID`（bigint，自增）

**外键**：4 条 ｜ `CategoryID` → `ACDC.EventCategory.ID`；`EventLevelID` → `ACDC.EventLevel.ID`；`EventTypeID` → `ACDC.EventType.ID`；`SystemTypeID` → `ACDC.SystemType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `SystemTypeID` | bigint | 否 |  | 系统类型 → SystemType.ID |
| 3 | `AlarmCode` | int | 否 |  | 报警代码（控制器内编号，与 SystemType 组合唯一） |
| 4 | `DefaultText` | nvarchar(255) | 否 |  | 默认英文文本 |
| 5 | `LanguageConstant` | nvarchar(250) | 是 |  | 多语言资源键 |
| 6 | `EventTypeID` | int | 否 |  | 事件类型 → EventType.ID |
| 7 | `EventLevelID` | int | 否 |  | 事件级别 → EventLevel.ID |
| 8 | `CategoryID` | int | 否 |  | 事件类别 → EventCategory.ID（现场新增列） |

#### `ACDC.EventType`　｜　48 行（精确）　｜　2 列

**作用**：事件类型字典，48 行（信息/警告/故障/操作等）。

**主键**：`ID`（int）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | int | 否 | PK | 自增主键 |
| 2 | `LanguageConstant` | nvarchar(100) | 是 |  | 多语言资源键（界面显示用，不含正文） |

#### `ACDC.EventLevel`　｜　4 行（精确）　｜　2 列

**作用**：事件级别字典，4 行。

**主键**：`ID`（int）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | int | 否 | PK | 自增主键 |
| 2 | `LanguageConstant` | nvarchar(100) | 是 |  | 多语言资源键（界面显示用，不含正文） |

#### `ACDC.EventCategory`　｜　4 行（精确）　｜　2 列

**作用**：事件类别字典，4 行。现场新增，官方文档无此表。

**主键**：`ID`（int）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | int | 否 | PK | 自增主键 |
| 2 | `LanguageConstant` | nvarchar(100) | 否 |  | 多语言资源键（界面显示用，不含正文） |

#### `ACDC.EventExtraInformation`　｜　10,662,080 行（精确）　｜　2 列

**作用**：事件附加信息正文（JSON），1066 万行，与事件近乎 1:1。事件参数实际走这里，不走 `EventParameter*`。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Information` | nvarchar(MAX) | 是 |  | 事件附加信息 JSON |

#### `ACDC.EventToEventExtraInformation`　｜　10,662,095 行（精确）　｜　3 列

**作用**：事件↔附加信息连接表，1066 万行。

**主键**：`EventID`（bigint） + `ExtraInformationTypeID`（bigint）

**外键**：3 条 ｜ `EventID` → `ACDC.Event.ID`；`EventExtraInformationID` → `ACDC.EventExtraInformation.ID`；`ExtraInformationTypeID` → `ACDC.ExtraInformationType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `EventID` | bigint | 否 | PK | → `ACDC.Event.ID` |
| 2 | `ExtraInformationTypeID` | bigint | 否 | PK | → `ACDC.ExtraInformationType.ID` |
| 3 | `EventExtraInformationID` | bigint | 否 |  | → `ACDC.EventExtraInformation.ID` |

#### `ACDC.EventExtraParameterType`　｜　0 行（精确）　｜　7 列　｜　**空表**

**作用**：事件附加参数类型字典。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `ParameterGroupingID` → `ACDC.ParameterGrouping.ID`；`SystemTypeID` → `ACDC.SystemType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `SystemTypeID` | bigint | 否 |  | → `ACDC.SystemType.ID` |
| 3 | `ParameterNumber` | bigint | 否 |  | 参数序号（系统内编号） |
| 4 | `ConversionRule` | varchar(30) | 是 |  | 单位换算规则（JSON） |
| 5 | `ShortDescription` | nvarchar(255) | 是 |  | 简称（界面显示） |
| 6 | `LanguageConstant` | nvarchar(255) | 是 |  | 多语言资源键（界面显示用，不含正文） |
| 7 | `ParameterGroupingID` | bigint | 是 |  | → `ACDC.ParameterGrouping.ID` |

#### `ACDC.EventParameterFloat`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：事件参数（浮点）表。**现场 0 行**，参数已改走 JSON。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `EventID` → `ACDC.Event.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `EventID` | bigint | 否 |  | → `ACDC.Event.ID` |
| 3 | `ParameterNumber` | int | 否 |  | 参数序号（系统内编号） |
| 4 | `ItemValue` | float | 否 |  | 参数值 |

#### `ACDC.EventParameterInt`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：事件参数（整数）表。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `EventID` → `ACDC.Event.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `EventID` | bigint | 否 |  | → `ACDC.Event.ID` |
| 3 | `ParameterNumber` | int | 否 |  | 参数序号（系统内编号） |
| 4 | `ItemValue` | int | 否 |  | 参数值 |

#### `ACDC.EventParameterString`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：事件参数（字符串）表。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `EventID` → `ACDC.Event.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `EventID` | bigint | 否 |  | → `ACDC.Event.ID` |
| 3 | `ParameterNumber` | int | 否 |  | 参数序号（系统内编号） |
| 4 | `ItemValue` | nvarchar(50) | 否 |  | 参数值 |

#### `ACDC.EventToTool`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：事件↔工具连接表。**现场 0 行**——事件未挂工具维度，工具告警只能在报文里看。

**主键**：`EventID`（bigint） + `ToolID`（bigint）

**外键**：2 条 ｜ `EventID` → `ACDC.Event.ID`；`ToolID` → `ACDC.Tool.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `EventID` | bigint | 否 | PK | → `ACDC.Event.ID` |
| 2 | `ToolID` | bigint | 否 | PK | → `ACDC.Tool.ID` |

#### `ACDC.EventToResult`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：事件↔结果连接表。**现场 0 行**——无法直接由事件跳到它影响的那条结果。

**主键**：`EventID`（bigint） + `ResultID`（bigint）

**外键**：2 条 ｜ `EventID` → `ACDC.Event.ID`；`ResultID` → `ACDC.Result.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `EventID` | bigint | 否 | PK | → `ACDC.Event.ID` |
| 2 | `ResultID` | bigint | 否 | PK | → `ACDC.Result.ID` |

#### `ACDC.EventToEventType`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：事件↔类型连接表。**现场 0 行**，类型直接存在 `EventCode` 上。

**主键**：`EventID`（bigint） + `EventTypeID`（int）

**外键**：2 条 ｜ `EventID` → `ACDC.Event.ID`；`EventTypeID` → `ACDC.EventType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `EventID` | bigint | 否 | PK | → `ACDC.Event.ID` |
| 2 | `EventTypeID` | int | 否 | PK | 事件类型 → ACDC.EventType.ID |

#### `ACDC.EventToToolPart`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：事件↔工具部件连接表。**现场 0 行**。

**主键**：`EventID`（bigint） + `ToolPartID`（bigint）

**外键**：2 条 ｜ `EventID` → `ACDC.Event.ID`；`ToolPartID` → `ACDC.ToolPart.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `EventID` | bigint | 否 | PK | → `ACDC.Event.ID` |
| 2 | `ToolPartID` | bigint | 否 | PK | 工具部件 → ACDC.ToolPart.ID |

> 注：本节列出的 ACDC.ServiceLog、ACDC.ServiceLogToDocument 在生产库中未找到，属版本差异。

## 3.8 报表聚合与最新值（Reporting）

ToolsNet Web 的报表不直接扫 2300 万行的 `Result`，而是走预聚合与「最新值缓存」。`FactsForResult` 159 万行是**按时间粒度 × 单元 × 程序 × 位置 × 状态预聚合的结果计数**，是做产能/合格率看板的首选表；`LatestResultPerUnit/Program/Tool` 三张表是各维度的「最后一条结果」缓存，用于首页状态灯；`SystemLatestValues`/`SystemLostValues` 记录采集服务的同步游标。做 BI 时先看这一域，能省掉 90% 的全表扫描。

#### `ACDC.FactsForResult`　｜　1,588,568 行（精确）　｜　8 列

**作用**：**结果预聚合事实表，159 万行，8 列，复合主键**（TimeLevelDimension + TimeLevel + UnitID + ProgramID + PositionID + ResultStatusTypeID）。`NumberOfResults` 是该维度组合的结果数，`NumberOfResultsByCreateDate` 是按入库日期统计的另一口径。做产能、合格率、节拍看板直接查这张表，比扫 `Result` 快两个数量级。

**主键**：`TimeLevelDimension`（int） + `TimeLevel`（datetime） + `UnitID`（bigint） + `ProgramID`（bigint） + `PositionID`（bigint） + `ResultStatusTypeID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `TimeLevelDimension` | int | 否 | PK | 时间粒度编码（联合主键）→ TimeLevelDimension |
| 2 | `TimeLevel` | datetime | 否 | PK | 粒度区间起点（联合主键） |
| 3 | `UnitID` | bigint | 否 | PK | 控制器 → Unit.ID（联合主键） |
| 4 | `ProgramID` | bigint | 否 | PK | 程序 → Program.ID（联合主键） |
| 5 | `PositionID` | bigint | 否 | PK | 位置 → Position.ID（联合主键） |
| 6 | `ResultStatusTypeID` | bigint | 否 | PK | 状态 → ResultStatusType.ID（联合主键） |
| 7 | `NumberOfResults` | int | 否 |  | 该维度组合的结果条数 |
| 8 | `NumberOfResultsByCreateDate` | int | 否 |  | 同维度下按入库日期统计的条数（另一口径） |

#### `ACDC.TimeLevelDimension`　｜　23,075 行（精确）　｜　5 列

**作用**：时间粒度字典，23,075 行。`TimeLevelDimension` 是粒度编码（小时/班/天/周），`TimeLevelFrom`/`To` 是该粒度区间的起止，`TimeLevelFormat` 是显示格式。与 `FactsForResult` 联合使用。

**主键**：`TimeLevelDimension`（int） + `TimeLevel`（datetime）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `TimeLevelDimension` | int | 否 | PK | 粒度编码（0=小时，其余见 TimeLevelFormat） |
| 2 | `TimeLevel` | datetime | 否 | PK | 粒度区间起点 |
| 3 | `TimeLevelFrom` | datetime | 否 |  | 区间起 |
| 4 | `TimeLevelTo` | datetime | 否 |  | 区间止 |
| 5 | `TimeLevelFormat` | varchar(20) | 否 |  | 显示格式 |

#### `ACDC.LatestResultPerProgram`　｜　2,923 行（精确）　｜　4 列

**作用**：各程序的最后一条结果缓存，2923 行（1:1 于程序）。首页「程序最新状态」用，别当历史表。

**主键**：`OriginalProgramID`（bigint）

**外键**：2 条 ｜ `OriginalProgramID` → `ACDC.Program.ID`；`ResultID` → `ACDC.Result.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `OriginalProgramID` | bigint | 否 | PK | 原始程序 → ACDC.Program.ID |
| 2 | `ResultID` | bigint | 是 |  | → `ACDC.Result.ID` |
| 3 | `ResultDateTime` | datetime | 否 |  | 时间 |
| 4 | `ResultInsertDateTime` | datetime | 否 |  | 时间 |

#### `ACDC.LatestResultPerTool`　｜　520 行（精确）　｜　5 列

**作用**：各工具的最后一条结果缓存，520 行，多一列 `DeviceLocationID`。

**主键**：`ToolID`（bigint）

**外键**：3 条 ｜ `DeviceLocationID` → `ACDC.DeviceLocation.ID`；`ResultID` → `ACDC.Result.ID`；`ToolID` → `ACDC.Tool.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ToolID` | bigint | 否 | PK | → `ACDC.Tool.ID` |
| 2 | `ResultID` | bigint | 是 |  | → `ACDC.Result.ID` |
| 3 | `ResultDateTime` | datetime | 否 |  | 时间 |
| 4 | `ResultInsertDateTime` | datetime | 否 |  | 时间 |
| 5 | `DeviceLocationID` | bigint | 是 |  | → `ACDC.DeviceLocation.ID` |

#### `ACDC.LatestResultPerUnit`　｜　459 行（精确）　｜　4 列

**作用**：各单元的最后一条结果缓存，459 行。

**主键**：`UnitID`（bigint）

**外键**：2 条 ｜ `ResultID` → `ACDC.Result.ID`；`UnitID` → `ACDC.Unit.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `UnitID` | bigint | 否 | PK | → `ACDC.Unit.ID` |
| 2 | `ResultID` | bigint | 是 |  | → `ACDC.Result.ID` |
| 3 | `ResultDateTime` | datetime | 否 |  | 时间 |
| 4 | `ResultInsertDateTime` | datetime | 否 |  | 时间 |

#### `ACDC.SystemLatestValues`　｜　2,033 行（精确）　｜　4 列

**作用**：采集同步游标（消息类型 + 序号 + 最新时间），2033 行。判断「采集服务追到哪了」靠它。

**主键**：无（堆表）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | nvarchar(50) | 否 |  | 自增主键 |
| 2 | `MessageType` | int | 否 |  | 消息类型（结果/事件/程序） |
| 3 | `SequenceNumber` | bigint | 否 |  | 已处理到的最大序号 |
| 4 | `LatestDateTime` | datetime | 是 |  | 已处理到的最新时间 |

#### `ACDC.SystemLostValues`　｜　0 行（精确）　｜　5 列　｜　**空表**

**作用**：采集丢失的消息段（消息类型、状态、序号、创建时间）。**现场 0 行**——没有丢包记录，链路健康。

**主键**：无（堆表）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | nvarchar(50) | 否 |  | 自增主键 |
| 2 | `MessageType` | int | 否 |  | 丢失的消息类型 |
| 3 | `Status` | smallint | 否 |  | 丢失状态 |
| 4 | `SequenceNumber` | bigint | 否 |  | 丢失起始序号 |
| 5 | `CreationDateTime` | datetime | 否 |  | 记录创建时间 |

#### `ACDC.ArchiveReportingStructure`　｜　1,190 行（精确）　｜　7 列

**作用**：归档报表结构路径快照，1190 行。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `PathGroupID` | bigint | 否 |  | 路径分组 → ACDC.ReportStructurePathGroup.ID |
| 3 | `PathGroup` | nvarchar(50) | 否 |  | 路径分组名 |
| 4 | `PathID` | bigint | 否 |  | 路径 → ACDC.ReportStructurePath.ID |
| 5 | `Path` | nvarchar(500) | 否 |  | 路径 |
| 6 | `PathSortIndex` | int | 否 |  | 路径排序号 |
| 7 | `UnitID` | bigint | 否 |  | Unit 标识（无显式外键约束） |

#### `ACDC.ReportStructurePath`　｜　31 行（精确）　｜　4 列

**作用**：报表结构路径字典（产线/工位树的路径定义），31 行。现场新增，官方文档无。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `PathGroupID` → `ACDC.ReportStructurePathGroup.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Path` | nvarchar(400) | 否 |  | 路径 |
| 3 | `PathSortIndex` | int | 否 |  | 路径排序号 |
| 4 | `PathGroupID` | bigint | 否 |  | 路径分组 → ACDC.ReportStructurePathGroup.ID |

#### `ACDC.ReportStructurePathToUnit`　｜　964 行（精确）　｜　3 列

**作用**：报表路径↔单元映射，964 行。决定 Web 报表里每台控制器挂在哪一层。

**主键**：`PathID`（bigint） + `UnitID`（bigint）

**外键**：2 条 ｜ `PathID` → `ACDC.ReportStructurePath.ID`；`UnitID` → `ACDC.Unit.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `PathID` | bigint | 否 | PK | 路径 → ACDC.ReportStructurePath.ID |
| 2 | `UnitID` | bigint | 否 | PK | → `ACDC.Unit.ID` |
| 3 | `Hidden` | bit | 否 |  | 是否隐藏 |

#### `ACDC.ReportStructurePathGroup`　｜　1 行（精确）　｜　2 列

**作用**：报表路径分组，1 行。现场新增。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ShortDescription` | nvarchar(50) | 是 |  | 简称（界面显示） |

#### `ACDC.ReportStructurePathGroupToAD`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：报表路径分组↔AD 域对象映射。**现场 0 行**。

**主键**：`ReportStructurePathGroupID`（bigint） + `ADReference`（nvarchar(255)）

**外键**：1 条 ｜ `ReportStructurePathGroupID` → `ACDC.ReportStructurePathGroup.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ReportStructurePathGroupID` | bigint | 否 | PK | → `ACDC.ReportStructurePathGroup.ID` |
| 2 | `ADReference` | nvarchar(255) | 否 | PK | — |

#### `ACDC.SystemTypeToReportStructurePath`　｜　36 行（精确）　｜　2 列

**作用**：系统类型↔报表路径映射，36 行。

**主键**：无（堆表）

**外键**：2 条 ｜ `ReportStructurePathID` → `ACDC.ReportStructurePath.ID`；`SystemTypeID` → `ACDC.SystemType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `SystemTypeID` | bigint | 否 |  | → `ACDC.SystemType.ID` |
| 2 | `ReportStructurePathID` | bigint | 否 |  | → `ACDC.ReportStructurePath.ID` |

## 3.9 装配控制扩展（Pc 系列，未启用）

`Pc*` 是 ToolsNet 的「螺栓级/产品级装配控制」模块（Plant/Product Control），按 VIN、螺栓号、主轴、操作员维度组织结果，是比 `Result` 更贴近整车装配语义的一层。**现场这 16 张表全部为 0 行**，说明该模块有表结构但从未启用。如果江淮后续要做「一车一档、螺栓级追溯」，这一域就是现成的落点，不需要改库。

#### `ACDC.PcBoltDetailResult`　｜　0 行（精确）　｜　20 列　｜　**空表**

**作用**：螺栓级结果明细（20 列）：主轴、套筒、螺栓号、通道、模式、工具、操作员、位置、状态。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：5 条 ｜ `ToolID` → `ACDC.PcDevice.ID`；`LocationID` → `ACDC.PcLocation.ID`；`OperatorID` → `ACDC.PcOperator.ID`；`ResultStatusTypeID` → `ACDC.ResultStatusType.ID`；`TighteningResultID` → `ACDC.PcTighteningResult.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `TighteningResultID` | bigint | 否 |  | → `ACDC.PcTighteningResult.ID` |
| 3 | `Name` | nvarchar(100) | 是 |  | 名称 |
| 4 | `Description` | nvarchar(500) | 是 |  | 描述 |
| 5 | `TighteningID` | nvarchar(255) | 是 |  | Tightening 标识（无显式外键约束） |
| 6 | `Identifier` | nvarchar(50) | 否 |  | 业务标识符 |
| 7 | `Socket` | nvarchar(50) | 是 |  | — |
| 8 | `OpBoltNumber` | nvarchar(50) | 是 |  | 编号 |
| 9 | `SpindleID` | nvarchar(50) | 是 |  | Spindle 标识（无显式外键约束） |
| 10 | `SpindleType` | nvarchar(50) | 是 |  | — |
| 11 | `TimeStamp` | datetime2 | 否 |  | 时间戳（并发控制/行版本） |
| 12 | `StatusCode` | nvarchar(MAX) | 是 |  | 状态码 |
| 13 | `ResultStatusTypeID` | bigint | 否 |  | → `ACDC.ResultStatusType.ID` |
| 14 | `Program` | nvarchar(50) | 是 |  | — |
| 15 | `ChannelNumber` | int | 是 |  | 通道号（多通道控制器） |
| 16 | `Mode` | int | 是 |  | — |
| 17 | `ToolID` | bigint | 是 |  | → `ACDC.PcDevice.ID` |
| 18 | `OperatorID` | bigint | 是 |  | → `ACDC.PcOperator.ID` |
| 19 | `LocationID` | bigint | 是 |  | → `ACDC.PcLocation.ID` |
| 20 | `Created` | datetime | 否 |  | 创建时间 |

#### `ACDC.PcBoltDetailResultValueLegacy`　｜　0 行（精确）　｜　9 列　｜　**空表**

**作用**：螺栓级结果的旧版值表（Torque/Angle 及上下限与单位）。**现场 0 行**。

**主键**：`BoltDetailResultID`（bigint）

**外键**：1 条 ｜ `BoltDetailResultID` → `ACDC.PcBoltDetailResult.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `BoltDetailResultID` | bigint | 否 | PK | 螺栓级结果 → PcBoltDetailResult.ID |
| 2 | `Torque` | float | 是 |  | 螺栓扭矩值 |
| 3 | `TorqueMin` | float | 是 |  | 螺栓扭矩下限 |
| 4 | `TorqueMax` | float | 是 |  | 螺栓扭矩上限 |
| 5 | `TorqueUnit` | nvarchar(25) | 是 |  | 扭矩单位 |
| 6 | `Angle` | float | 是 |  | 螺栓角度值 |
| 7 | `AngleMin` | float | 是 |  | 螺栓角度下限 |
| 8 | `AngleMax` | float | 是 |  | 螺栓角度上限 |
| 9 | `AngleUnit` | nvarchar(25) | 是 |  | 角度单位 |

#### `ACDC.PcBoltDetailNOKReason`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：螺栓级 NOK 原因关联。**现场 0 行**。

**主键**：`BoltDetailResultID`（bigint） + `NOKReasonID`（bigint）

**外键**：2 条 ｜ `BoltDetailResultID` → `ACDC.PcBoltDetailResult.ID`；`NOKReasonID` → `ACDC.PcNOKReason.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `BoltDetailResultID` | bigint | 否 | PK | → `ACDC.PcBoltDetailResult.ID` |
| 2 | `NOKReasonID` | bigint | 否 | PK | → `ACDC.PcNOKReason.ID` |

#### `ACDC.PcTighteningResult`　｜　0 行（精确）　｜　16 列　｜　**空表**

**作用**：产品级拧紧结果（目标 OK 数、实际 OK/NOK 数、操作员、位置）。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：4 条 ｜ `LocationID` → `ACDC.PcLocation.ID`；`OperatorID` → `ACDC.PcOperator.ID`；`ResultDataID` → `ACDC.PcResultData.ID`；`ResultStatusTypeID` → `ACDC.ResultStatusType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ResultDataID` | bigint | 否 |  | → `ACDC.PcResultData.ID` |
| 3 | `Identifier` | nvarchar(100) | 否 |  | 业务标识符 |
| 4 | `Name` | nvarchar(100) | 否 |  | 名称 |
| 5 | `Description` | nvarchar(500) | 是 |  | 描述 |
| 6 | `Variant` | nvarchar(50) | 是 |  | — |
| 7 | `ResultStatusTypeID` | bigint | 否 |  | → `ACDC.ResultStatusType.ID` |
| 8 | `NokReason` | int | 是 |  | — |
| 9 | `TimeStamp` | datetime2 | 否 |  | 时间戳（并发控制/行版本） |
| 10 | `Mode` | int | 是 |  | — |
| 11 | `TargetNumberOfOK` | int | 是 |  | — |
| 12 | `ActualNumberOfOK` | int | 是 |  | — |
| 13 | `ActualNumberOfNOK` | int | 是 |  | — |
| 14 | `OperatorID` | bigint | 是 |  | → `ACDC.PcOperator.ID` |
| 16 | `LocationID` | bigint | 是 |  | → `ACDC.PcLocation.ID` |
| 17 | `Created` | datetime | 否 |  | 创建时间 |

#### `ACDC.PcOtherAssemblyResult`　｜　0 行（精确）　｜　16 列　｜　**空表**

**作用**：产品级其他装配结果（条码、结果 JSON）。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：5 条 ｜ `DeviceID` → `ACDC.PcDevice.ID`；`LocationID` → `ACDC.PcLocation.ID`；`OperatorID` → `ACDC.PcOperator.ID`；`ResultDataID` → `ACDC.PcResultData.ID`；`ResultStatusTypeID` → `ACDC.ResultStatusType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ResultDataID` | bigint | 否 |  | → `ACDC.PcResultData.ID` |
| 3 | `Identifier` | nvarchar(100) | 否 |  | 业务标识符 |
| 4 | `Type` | nvarchar(100) | 是 |  | — |
| 5 | `Name` | nvarchar(100) | 是 |  | 名称 |
| 6 | `Description` | nvarchar(500) | 是 |  | 描述 |
| 8 | `ResultStatusTypeID` | bigint | 否 |  | → `ACDC.ResultStatusType.ID` |
| 9 | `NokReason` | int | 是 |  | — |
| 10 | `TimeStamp` | datetime2 | 否 |  | 时间戳（并发控制/行版本） |
| 11 | `Mode` | int | 是 |  | — |
| 12 | `OperatorID` | bigint | 是 |  | → `ACDC.PcOperator.ID` |
| 13 | `DeviceID` | bigint | 是 |  | → `ACDC.PcDevice.ID` |
| 14 | `LocationID` | bigint | 是 |  | → `ACDC.PcLocation.ID` |
| 15 | `Barcode` | nvarchar(2048) | 是 |  | — |
| 16 | `ResultInformation` | nvarchar(MAX) | 是 |  | — |
| 17 | `Created` | datetime | 否 |  | 创建时间 |

#### `ACDC.PcOtherAssemblyNOKReason`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：其他装配 NOK 原因关联。**现场 0 行**。

**主键**：`OtherAssemblyResultID`（bigint） + `NOKReasonID`（bigint）

**外键**：2 条 ｜ `NOKReasonID` → `ACDC.PcNOKReason.ID`；`OtherAssemblyResultID` → `ACDC.PcOtherAssemblyResult.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `OtherAssemblyResultID` | bigint | 否 | PK | → `ACDC.PcOtherAssemblyResult.ID` |
| 2 | `NOKReasonID` | bigint | 否 | PK | → `ACDC.PcNOKReason.ID` |

#### `ACDC.PcResultData`　｜　0 行（精确）　｜　13 列　｜　**空表**

**作用**：装配结果统一头表（时间、来源位置、应用名/版本/厂商、产品、是否配方）。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `OriginLocationID` → `ACDC.PcLocation.ID`；`ProductID` → `ACDC.PcProduct.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ResultID` | nvarchar(255) | 是 |  | Result 标识（无显式外键约束） |
| 3 | `TimeStamp` | datetime2 | 否 |  | 时间戳（并发控制/行版本） |
| 4 | `OriginLocationID` | bigint | 是 |  | → `ACDC.PcLocation.ID` |
| 5 | `AppVersion` | nvarchar(10) | 是 |  | — |
| 6 | `AppManufacturer` | nvarchar(255) | 是 |  | — |
| 7 | `AppName` | nvarchar(100) | 是 |  | 名称 |
| 8 | `ProductID` | bigint | 否 |  | → `ACDC.PcProduct.ID` |
| 9 | `IsRecipe` | bit | 是 |  | 布尔标志 |
| 10 | `AdditionalAttributes` | nvarchar(MAX) | 是 |  | — |
| 11 | `Created` | datetime | 否 |  | 创建时间 |
| 12 | `SignInTimestamp` | datetime2 | 是 |  | — |
| 13 | `SignOutTimestamp` | datetime2 | 是 |  | — |

#### `ACDC.PcProduct`　｜　0 行（精确）　｜　9 列　｜　**空表**

**作用**：产品（整车/总成）主表：PIN、VIN、序列、首末结果时间、状态、车型。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `ResultStatusTypeID` → `ACDC.ResultStatusType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `PIN` | nvarchar(50) | 否 |  | — |
| 3 | `VIN` | nvarchar(50) | 是 |  | — |
| 5 | `Sequence` | nvarchar(50) | 是 |  | — |
| 7 | `FirstResultTimeStamp` | datetime2 | 是 |  | — |
| 8 | `LastResultTimeStamp` | datetime2 | 是 |  | — |
| 9 | `ResultStatusTypeID` | bigint | 否 |  | → `ACDC.ResultStatusType.ID` |
| 10 | `Created` | datetime | 否 |  | 创建时间 |
| 11 | `Model` | nvarchar(100) | 是 |  | — |

#### `ACDC.PcProductNOKReason`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：产品 NOK 原因关联。**现场 0 行**。

**主键**：`ProductID`（bigint） + `NOKReasonID`（bigint） + `Timestamp`（datetime2）

**外键**：3 条 ｜ `NOKReasonID` → `ACDC.PcNOKReason.ID`；`ProductID` → `ACDC.PcProduct.ID`；`ResultDataID` → `ACDC.PcResultData.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ProductID` | bigint | 否 | PK | → `ACDC.PcProduct.ID` |
| 2 | `NOKReasonID` | bigint | 否 | PK | → `ACDC.PcNOKReason.ID` |
| 3 | `Timestamp` | datetime2 | 否 | PK | 时间戳 |
| 4 | `ResultDataID` | bigint | 是 |  | → `ACDC.PcResultData.ID` |

#### `ACDC.PcProductToPRCode`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：产品↔PR 码关联。**现场 0 行**。

**主键**：`ProductID`（bigint） + `PRCodeID`（bigint）

**外键**：2 条 ｜ `PRCodeID` → `ACDC.PcPRCode.ID`；`ProductID` → `ACDC.PcProduct.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ProductID` | bigint | 否 | PK | → `ACDC.PcProduct.ID` |
| 2 | `PRCodeID` | bigint | 否 | PK | → `ACDC.PcPRCode.ID` |

#### `ACDC.PcPRCode`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：PR 码（生产需求码）字典。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `PRFamilyID` → `ACDC.PcPRFamily.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `PRFamilyID` | bigint | 否 |  | → `ACDC.PcPRFamily.ID` |
| 3 | `Name` | nvarchar(50) | 否 |  | 名称 |
| 4 | `Description` | nvarchar(500) | 是 |  | 描述 |

#### `ACDC.PcPRFamily`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：PR 码族字典。**现场 0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Name` | nvarchar(50) | 否 |  | 名称 |
| 3 | `Description` | nvarchar(500) | 是 |  | 描述 |

#### `ACDC.PcDevice`　｜　0 行（精确）　｜　13 列　｜　**空表**

**作用**：装配设备（设备 ID、IP、端口、父设备、属性）。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `ParentID` → `ACDC.PcDevice.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `DeviceID` | nvarchar(255) | 否 |  | Device 标识（无显式外键约束） |
| 3 | `Name` | nvarchar(100) | 否 |  | 名称 |
| 4 | `Description` | nvarchar(255) | 是 |  | 描述 |
| 5 | `Ip` | nvarchar(50) | 是 |  | IP 地址 |
| 6 | `OpStationID` | nvarchar(20) | 是 |  | OpStation 标识（无显式外键约束） |
| 7 | `Port` | int | 是 |  | 端口号 |
| 8 | `ParentID` | bigint | 是 |  | → `ACDC.PcDevice.ID` |
| 9 | `Attributes` | nvarchar(MAX) | 是 |  | — |
| 10 | `Created` | datetime | 否 |  | 创建时间 |
| 11 | `Class` | varchar(30) | 是 |  | — |
| 12 | `Type` | varchar(50) | 是 |  | — |
| 13 | `SerialNumber` | varchar(100) | 是 |  | 硬件序列号 |

#### `ACDC.PcLocation`　｜　0 行（精确）　｜　10 列　｜　**空表**

**作用**：装配位置（主机名、IP、父位置、是否工位）。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `ParentID` → `ACDC.PcLocation.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `LocationID` | nvarchar(255) | 否 |  | Location 标识（无显式外键约束） |
| 3 | `Name` | nvarchar(50) | 否 |  | 名称 |
| 4 | `Description` | nvarchar(500) | 是 |  | 描述 |
| 5 | `HostName` | nvarchar(50) | 是 |  | 主机名 |
| 6 | `Ip` | nvarchar(50) | 是 |  | IP 地址 |
| 7 | `ParentID` | bigint | 是 |  | → `ACDC.PcLocation.ID` |
| 8 | `Attributes` | nvarchar(MAX) | 是 |  | — |
| 9 | `Created` | datetime | 否 |  | 创建时间 |
| 10 | `IsStation` | bit | 是 |  | 布尔标志 |

#### `ACDC.PcOperator`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：操作员。**现场 0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 3 | `Name` | nvarchar(100) | 否 |  | 名称 |
| 4 | `Attributes` | nvarchar(MAX) | 是 |  | — |
| 5 | `Created` | datetime | 否 |  | 创建时间 |

#### `ACDC.PcNOKReason`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：NOK 原因代码字典（代码、描述）。**现场 0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Code` | nvarchar(255) | 否 |  | 编码 |
| 3 | `Description` | nvarchar(255) | 是 |  | 描述 |
| 4 | `DbModified` | datetime2 | 是 |  | — |

## 3.10 归档接口（Archive*）

归档库在**另一个数据库**里，本次调查未覆盖（现场库中 `TighteningResult_Archive` 等 8 张归档表不存在）。采集库这一侧的 `Archive*` 表是归档服务的「影子表/查找表」：把单元、程序、位置、班次的名称冗余一份，保证归档库脱离采集库也能独立查询。**现场全部 0 行**——归档任务未运行或归档库独立部署。

#### `ACDC.ArchivePositionBase`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：归档用位置名称快照（位置 ID/名/标识）。**现场 0 行**。

**主键**：`PositionID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `PositionID` | bigint | 否 | PK | Position 标识（无显式外键约束） |
| 2 | `PositionName` | nvarchar(50) | 是 |  | 名称 |
| 3 | `PositionIdentifier` | nvarchar(50) | 是 |  | — |

#### `ACDC.ArchiveProgramBase`　｜　0 行（精确）　｜　5 列　｜　**空表**

**作用**：归档用程序名称快照（程序 ID/名/号/时间/原始 ID）。**现场 0 行**。

**主键**：`ProgramID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ProgramID` | bigint | 否 | PK | Program 标识（无显式外键约束） |
| 2 | `ProgramName` | nvarchar(100) | 否 |  | 程序名 |
| 3 | `ProgramNumber` | int | 否 |  | 程序号 |
| 4 | `ProgramDateTime` | datetime | 否 |  | 时间 |
| 5 | `OriginalProgramID` | bigint | 是 |  | 原始程序 → ACDC.Program.ID |

#### `ACDC.ArchiveSearchLookup`　｜　0 行（精确）　｜　15 列　｜　**空表**

**作用**：归档检索查找表（15 列，归档查询的索引缓存）。**现场 0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Path` | nvarchar(500) | 否 |  | 路径 |
| 3 | `SystemTypeID` | bigint | 否 |  | SystemType 标识（无显式外键约束） |
| 4 | `SystemTypeLanguageConstant` | nvarchar(100) | 否 |  | — |
| 5 | `UnitID` | bigint | 否 |  | Unit 标识（无显式外键约束） |
| 6 | `UnitName` | nvarchar(100) | 否 |  | 名称 |
| 7 | `OriginalUnitID` | bigint | 否 |  | 原始单元 → ACDC.Unit.ID |
| 8 | `OriginalUnitName` | nvarchar(100) | 否 |  | 名称 |
| 9 | `ProgramID` | bigint | 否 |  | Program 标识（无显式外键约束） |
| 10 | `ProgramName` | nvarchar(100) | 否 |  | 程序名 |
| 11 | `OriginalProgramID` | bigint | 否 |  | 原始程序 → ACDC.Program.ID |
| 12 | `OriginalProgramName` | nvarchar(100) | 否 |  | 名称 |
| 13 | `PositionID` | bigint | 否 |  | Position 标识（无显式外键约束） |
| 14 | `PositionName` | nvarchar(100) | 否 |  | 名称 |
| 15 | `PositionIdentifier` | nvarchar(50) | 否 |  | — |

#### `ACDC.ArchiveShiftLookup`　｜　0 行（精确）　｜　7 列　｜　**空表**

**作用**：归档用班次查找快照。**现场 0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ShiftGroupID` | bigint | 否 |  | 班次组 → ACDC.ShiftGroup.ID |
| 3 | `ShiftGroupName` | nvarchar(50) | 否 |  | 班次组名 |
| 4 | `ShiftID` | bigint | 否 |  | 班次 → ACDC.Shift.ID |
| 5 | `ShiftName` | nvarchar(50) | 否 |  | 班次名 |
| 6 | `ShiftStartTime` | datetime | 否 |  | 班次开始时刻 |
| 7 | `ShiftEndTime` | datetime | 否 |  | 班次结束时刻 |

#### `ACDC.ArchiveTarget`　｜　0 行（精确）　｜　8 列　｜　**空表**

**作用**：归档目标配置（连接信息、日期范围、是否锁定、已导出最大 ID）。**现场 0 行**——归档任务未配置。

**主键**：`TargetInfo`（varchar(255)）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `TargetInfo` | varchar(255) | 否 | PK | 归档目标连接信息 |
| 2 | `ConnectionInfo` | varchar(255) | 是 |  | — |
| 3 | `Start_YYYYMMDD` | int | 否 |  | 归档起始日期（YYYYMMDD） |
| 4 | `End_YYYYMMDD` | int | 否 |  | 归档截止日期（YYYYMMDD） |
| 5 | `ServiceConnectionInfo` | nvarchar(MAX) | 是 |  | 服务连接信息 |
| 6 | `IsLocked` | smallint | 是 |  | 是否锁定 |
| 7 | `LatestExportedID` | bigint | 是 |  | 已导出到的最大 ID |
| 8 | `BulkLatestExportedID` | bigint | 是 |  | 批量导出最大 ID |

#### `ACDC.ArchiveUnitBase`　｜　0 行（精确）　｜　5 列　｜　**空表**

**作用**：归档用单元名称快照。**现场 0 行**。

**主键**：`UnitID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `UnitID` | bigint | 否 | PK | Unit 标识（无显式外键约束） |
| 2 | `SystemTypeID` | bigint | 否 |  | SystemType 标识（无显式外键约束） |
| 3 | `SystemTypeLanguageConstant` | nvarchar(100) | 是 |  | — |
| 4 | `OriginalUnitID` | bigint | 是 |  | 原始单元 → ACDC.Unit.ID |
| 5 | `MasterUnitID` | bigint | 是 |  | 主单元 → ACDC.Unit.ID |

#### `ACDC.ArchiveUnitChangeLog`　｜　0 行（精确）　｜　5 列　｜　**空表**

**作用**：归档用单元变更快照。**现场 0 行**。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 自增主键 |
| 2 | `UnitID` | bigint | 否 |  | Unit 标识（无显式外键约束） |
| 3 | `ValidFromDateTime` | datetime | 否 |  | 生效时间 |
| 4 | `ValidUntilDateTime` | datetime | 否 |  | 失效时间 |
| 5 | `Name` | nvarchar(50) | 是 |  | 名称 |

#### `ACDC.ArchiveUnitProgramPosition`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：归档用「单元-程序-位置」三元组快照。**现场 0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `UnitID` | bigint | 否 |  | Unit 标识（无显式外键约束） |
| 3 | `ProgramID` | bigint | 否 |  | Program 标识（无显式外键约束） |
| 4 | `PositionID` | bigint | 否 |  | Position 标识（无显式外键约束） |

## 3.11 运维与迁移日志（Log 族）

数据生命周期与运维留痕。`MaintenanceLog`/`MaintenanceResult` 记录按保留天数删除历史数据的批次（现场 760 / 3188 行，说明**数据清理任务在跑**）；`MigrationLog` 记录结构升级迁移；`MergeLog` 记录单元/工具重复录入的合并操作；`ExportLog` 记录导出任务。排查「数据为什么少了」「为什么有重复单元」时，先看这一域。

#### `ACDC.MaintenanceLog`　｜　760 行（精确）　｜　7 列

**作用**：数据维护任务日志（维护类型、保留天数、起止时间、错误）。760 行，说明**按天保留策略在跑**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `MaintenanceType` | varchar(50) | 否 |  | 维护类型（清理/归档/迁移） |
| 3 | `DaysToKeep` | int | 是 |  | 保留天数 |
| 4 | `StartTime` | datetime | 否 |  | 开始时间/起点 |
| 5 | `ErrorNumber` | int | 是 |  | 错误号（0 表示成功） |
| 6 | `ErrorInfo` | nvarchar(255) | 是 |  | 错误描述 |
| 7 | `ErrorTime` | datetime | 是 |  | 错误发生时间 |

#### `ACDC.MaintenanceResult`　｜　3,188 行（精确）　｜　7 列

**作用**：数据维护结果明细（每张表删了多少行、耗时）。3188 行，可据此推算各表的历史清理量。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `MaintenanceLogId` → `ACDC.MaintenanceLog.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `MaintenanceLogId` | bigint | 否 |  | 维护日志 → MaintenanceLog.ID |
| 3 | `TableName` | varchar(50) | 否 |  | 被处理的表名 |
| 4 | `StartTime` | datetime | 否 |  | 开始时间/起点 |
| 5 | `EndTime` | datetime | 否 |  | 结束时间/终点 |
| 6 | `DeletedRowCount` | bigint | 否 |  | 删除行数 |
| 7 | `Duration` | int | 否 |  | 耗时（秒） |

#### `ACDC.MigrationLog`　｜　7 行（精确）　｜　7 列

**作用**：结构迁移日志（迁移类型、起止、错误）。7 行。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `MigrationType` | varchar(255) | 否 |  | 迁移类型 |
| 3 | `StartTime` | datetime | 否 |  | 开始时间/起点 |
| 4 | `EndTime` | datetime | 是 |  | 结束时间/终点 |
| 5 | `ErrorNumber` | int | 是 |  | 错误号（0 表示成功） |
| 6 | `ErrorInfo` | nvarchar(1000) | 是 |  | 错误描述 |
| 7 | `ErrorTime` | datetime | 是 |  | 错误发生时间 |

#### `ACDC.MigrationLogDetail`　｜　17 行（精确）　｜　10 列

**作用**：迁移明细（每数据集插入/更新/删除行数、最大 ID、耗时）。17 行。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `MigrationLogID` → `ACDC.MigrationLog.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `MigrationLogID` | bigint | 否 |  | 迁移日志 → MigrationLog.ID |
| 3 | `DataSetName` | varchar(255) | 否 |  | 数据集名（逻辑表组） |
| 4 | `StartTime` | datetime | 否 |  | 开始时间/起点 |
| 5 | `EndTime` | datetime | 是 |  | 结束时间/终点 |
| 6 | `InsertedRowCount` | bigint | 是 |  | 插入行数 |
| 7 | `UpdatedRowCount` | bigint | 是 |  | 更新行数 |
| 8 | `DeletedRowCount` | bigint | 是 |  | 删除行数 |
| 9 | `LatestID` | bigint | 是 |  | 已处理到的最大 ID（断点续做游标） |
| 10 | `Duration` | int | 是 |  | 耗时（秒） |

#### `ACDC.MergeLog`　｜　0 行（精确）　｜　7 列　｜　**空表**

**作用**：合并日志（重复单元/工具合并）。**现场 0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `MergeType` | varchar(255) | 否 |  | 合并类型 |
| 3 | `StartTime` | datetime | 否 |  | 开始时间/起点 |
| 4 | `EndTime` | datetime | 是 |  | 结束时间/终点 |
| 5 | `ErrorNumber` | int | 是 |  | 错误号（0 表示成功） |
| 6 | `ErrorInfo` | nvarchar(1000) | 是 |  | 错误描述 |
| 7 | `ErrorTime` | datetime | 是 |  | 错误发生时间 |

#### `ACDC.MergeLogDetail`　｜　0 行（精确）　｜　12 列　｜　**空表**

**作用**：合并明细（保留 ID / 删除 ID、事件与结果更新数）。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `MergeLogID` → `ACDC.MergeLog.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `MergeLogID` | bigint | 否 |  | → `ACDC.MergeLog.ID` |
| 3 | `MergeDetailType` | varchar(255) | 否 |  | 合并明细类型 |
| 4 | `SystemTypeID` | bigint | 否 |  | SystemType 标识（无显式外键约束） |
| 5 | `MergeKey` | nvarchar(100) | 否 |  | 合并判定键（判定为重复的依据） |
| 6 | `ID_ToKeep` | bigint | 否 |  | 保留的记录 ID |
| 7 | `ID_ToRemove` | bigint | 否 |  | 删除的记录 ID |
| 8 | `StartTime` | datetime | 否 |  | 开始时间/起点 |
| 9 | `EndTime` | datetime | 是 |  | 结束时间/终点 |
| 10 | `EventsUpdated` | bigint | 是 |  | 被重挂的事件数 |
| 11 | `ResultsUpdated` | bigint | 是 |  | 被重挂的结果数 |
| 12 | `Duration` | int | 是 |  | 耗时（秒） |

#### `ACDC.ExportLog`　｜　0 行（精确）　｜　8 列　｜　**空表**

**作用**：导出任务日志。**现场 0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ExportType` | varchar(255) | 否 |  | 导出类型 |
| 3 | `DaysOlderToExport` | int | 是 |  | 导出多少天前的数据 |
| 4 | `StartTime` | datetime | 否 |  | 开始时间/起点 |
| 5 | `EndTime` | datetime | 是 |  | 结束时间/终点 |
| 6 | `ErrorNumber` | int | 是 |  | 错误号（0 表示成功） |
| 7 | `ErrorInfo` | nvarchar(1000) | 是 |  | 错误描述 |
| 8 | `ErrorTime` | datetime | 是 |  | 错误发生时间 |

#### `ACDC.ExportLogDetail`　｜　0 行（精确）　｜　8 列　｜　**空表**

**作用**：导出明细（每数据集导出行数、最大 ID）。**现场 0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `ExportLogID` → `ACDC.ExportLog.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ExportLogID` | bigint | 否 |  | 导出日志 → ExportLog.ID |
| 3 | `DataSetName` | varchar(255) | 否 |  | 数据集名（逻辑表组） |
| 4 | `StartTime` | datetime | 否 |  | 开始时间/起点 |
| 5 | `EndTime` | datetime | 是 |  | 结束时间/终点 |
| 6 | `ExportedRowCount` | bigint | 是 |  | 导出行数 |
| 7 | `LatestExportedID` | bigint | 是 |  | 已导出到的最大 ID |
| 8 | `Duration` | int | 是 |  | 耗时（秒） |

#### `ACDC.SystemInfo`　｜　1 行（精确）　｜　7 列

**作用**：数据库自身标识，**仅 1 行**。`PlantName` 现场值是 `ToolsNetPlant`（默认值，未按工厂改名），`ReleaseVersion` = `ACDC 3.1`，`BatchLevel` = 9，`DataBaseType` = MSSQL。做多工厂部署时这一行是区分实例的关键。

**主键**：`DataBaseID`（uniqueidentifier）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `DataBaseID` | uniqueidentifier | 否 | PK | 数据库实例 GUID |
| 2 | `DataBaseType` | varchar(10) | 否 |  | 数据库类型（MSSQL） |
| 3 | `DataBaseVersion` | varchar(20) | 否 |  | 数据库引擎版本（15.0.2000.5） |
| 4 | `ToolsNetDataBaseVersion` | int | 否 |  | ToolsNet 数据库结构版本号（54） |
| 5 | `ReleaseVersion` | varchar(50) | 否 |  | 软件发布版本（ACDC 3.1） |
| 6 | `PlantName` | nvarchar(50) | 否 |  | 工厂名；现场为默认值 ToolsNetPlant，未按实际工厂改名 |
| 7 | `BatchLevel` | int | 是 |  | 批次层级（9） |

#### `ACDC.SystemInfoLog`　｜　201 行（精确）　｜　8 列

**作用**：数据库标识变更历史，201 行（每次版本升级追加一行）。

**主键**：无（堆表）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `DataBaseID` | uniqueidentifier | 否 |  | 数据库实例 GUID |
| 2 | `DataBaseType` | varchar(10) | 否 |  | 数据库类型（MSSQL） |
| 3 | `DataBaseVersion` | varchar(20) | 否 |  | 数据库引擎版本 |
| 4 | `ToolsNetDataBaseVersion` | int | 否 |  | ToolsNet 数据库结构版本号 |
| 5 | `ReleaseVersion` | varchar(50) | 否 |  | 软件发布版本（如 ACDC 3.1） |
| 6 | `PlantName` | nvarchar(50) | 否 |  | 工厂名（多工厂部署时区分实例） |
| 7 | `BatchLevel` | int | 是 |  | 批次层级 |
| 8 | `TimeStamp` | datetime | 是 |  | 时间戳（并发控制/行版本） |

## 3.12 基础字典与配置

体量小但决定语义的字典表。位置、类型、状态、批次操作、实体类型都在这。**中文项目里最常见的坑是把字典表当业务表 JOIN**——它们只有几十行，缺行会导致整条结果查不出来。

#### `ACDC.Position`　｜　54 行（精确）　｜　3 列

**作用**：位置字典，54 行。拧紧位置（哪颗螺栓/哪个工位），`Name` 与 `Identifier` 双列。**54 个位置对应 2345 万条结果，说明位置粒度较粗**，多数结果可能落在默认位置。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Name` | nvarchar(50) | 是 |  | 位置名 |
| 3 | `Identifier` | nvarchar(50) | 是 |  | 位置标识 |

#### `ACDC.BatchManipulationType`　｜　7 行（精确）　｜　3 列

**作用**：批次操作类型字典，7 行（增量/减量/重置/旁路等）。对应 `ResultStatusType` 的 8–12 号状态。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 自增主键 |
| 2 | `ShortDescription` | nvarchar(50) | 否 |  | 批次操作名（Increment/Decrement/Reset/Bypass 等） |
| 3 | `LanguageConstant` | nvarchar(50) | 否 |  | 多语言资源键（界面显示用，不含正文） |

#### `ACDC.EntityType`　｜　9 行（精确）　｜　3 列

**作用**：实体类型字典，9 行（结果/事件/程序/单元/工具等），供通用评论、历史、附件模块引用。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 自增主键 |
| 2 | `ShortDescription` | nvarchar(100) | 否 |  | 简称（界面显示） |
| 3 | `LanguageConstant` | nvarchar(100) | 是 |  | 多语言资源键（界面显示用，不含正文） |

#### `ACDC.RuleBase`　｜　96 行（精确）　｜　7 列

**作用**：规则引擎配置，96 行。`RuleGroupID` + `RuleSubGroupCode` + `RuleTypeCode` 三级定位，样例是 `INDEXMANAGEMENT` 组的索引管理规则（状态 `DONE`）——说明现场跑过一轮索引治理。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `RuleGroupID` → `ACDC.RuleGroup.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `RuleGroupID` | bigint | 否 |  | 规则组 → RuleGroup.ID |
| 3 | `RuleSubGroupCode` | nvarchar(50) | 否 |  | 规则子组编码 |
| 4 | `RuleTypeCode` | nvarchar(50) | 否 |  | 规则类型编码（如 02_ManageIndexes_On_EventCode） |
| 5 | `RuleTypeValue` | nvarchar(50) | 是 |  | 规则执行结果（DONE 表示已完成） |
| 6 | `RuleCode` | nvarchar(50) | 是 |  | 规则编码 |
| 7 | `RuleValue` | nvarchar(50) | 是 |  | 规则取值 |

#### `ACDC.RuleGroup`　｜　4 行（精确）　｜　3 列

**作用**：规则组字典，4 行。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 自增主键 |
| 2 | `ShortDescription` | nvarchar(100) | 是 |  | 简称（界面显示） |
| 3 | `LanguageConstant` | nvarchar(100) | 是 |  | 多语言资源键（界面显示用，不含正文） |


# 4 ToolsNet 应用库（59 张表）


## 4.1 用户、权限与个人化（ToolsNet 应用库）

`ToolsNet` schema 是**应用层库**，与采集库 `ACDC` 同库不同 schema，共 59 张表。用户、个人设置、收藏、报表路径、文档附件、评论都在这。现场只有 3 个用户账号、2 条个人设置、11 条用户上下文——**这套系统基本是「配置完就没人登录」的状态**，所有 Notifying 系列全空也印证了这一点。

#### `ToolsNet.UserBase`　｜　3 行（精确）　｜　4 列

**作用**：ToolsNet 登录账号，仅 3 行。字段：ID / UserName / FullName / EMail。**没有密码列**——认证走 AD 或应用层加密配置。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `UserName` | nvarchar(100) | 否 |  | 登录名 |
| 3 | `FullName` | nvarchar(100) | 否 |  | 姓名 |
| 4 | `EMail` | nvarchar(100) | 是 |  | 电子邮箱 |

#### `ToolsNet.UserContext`　｜　11 行（精确）　｜　4 列

**作用**：用户上下文（用户在某套筛选条件下的视图状态），11 行。`ContextValues` 是 JSON。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `UserID` → `ToolsNet.UserBase.ID`；`UserContextTypeID` → `ToolsNet.UserContextType.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `UserID` | bigint | 否 |  | 用户 → ToolsNet.UserBase.ID |
| 3 | `UserContextTypeID` | bigint | 否 |  | 上下文类型 → ToolsNet.UserContextType.ID |
| 4 | `ContextValues` | nvarchar(MAX) | 是 |  | 上下文内容（JSON） |

#### `ToolsNet.UserContextType`　｜　7 行（精确）　｜　2 列

**作用**：用户上下文类型字典，7 行。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 自增主键 |
| 2 | `Description` | nvarchar(255) | 否 |  | 描述 |

#### `ToolsNet.UserSettings`　｜　2 行（精确）　｜　2 列

**作用**：用户个人设置（JSON），2 行。

**主键**：`UserID`（bigint）

**外键**：1 条 ｜ `UserID` → `ToolsNet.UserBase.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `UserID` | bigint | 否 | PK | 用户 → ToolsNet.UserBase.ID |
| 2 | `SettingsValues` | text | 是 |  | 设置内容（JSON） |

#### `ToolsNet.GlobalUserContext`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：共享给所有用户的上下文，**0 行**。

**主键**：`UserContextID`（bigint）

**外键**：1 条 ｜ `UserContextID` → `ToolsNet.UserContext.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `UserContextID` | bigint | 否 | PK | 用户上下文 → ToolsNet.UserContext.ID |
| 2 | `CreatedBy` | bigint | 否 |  | 创建人 |

#### `ToolsNet.ApplicationBase`　｜　1 行（精确）　｜　3 列

**作用**：应用定义（应用类型 + 描述），1 行。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ApplicationType` | nvarchar(50) | 否 |  | 应用类型 |
| 3 | `Description` | nvarchar(255) | 是 |  | 描述 |

#### `ToolsNet.ApplicationSettings`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：应用级设置（JSON），**0 行**。

**主键**：`ApplicationID`（bigint）

**外键**：1 条 ｜ `ApplicationID` → `ToolsNet.ApplicationBase.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ApplicationID` | bigint | 否 | PK | 应用 → ToolsNet.ApplicationBase.ID |
| 2 | `SettingsValues` | nvarchar(MAX) | 是 |  | 设置内容（JSON） |

#### `ToolsNet.Feature`　｜　10 行（精确）　｜　3 列

**作用**：功能开关（功能名 + 备注），10 行。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 自增主键 |
| 2 | `FeatureName` | nvarchar(50) | 否 |  | 功能名 |
| 3 | `FeatureComment` | nvarchar(255) | 是 |  | 功能说明 |

#### `ToolsNet.FeatureToAD`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：功能↔AD 组映射（按域组控制功能可见性），**0 行**。

**主键**：`FeatureID`（bigint） + `ADReference`（nvarchar(255)）

**外键**：1 条 ｜ `FeatureID` → `ToolsNet.Feature.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `FeatureID` | bigint | 否 | PK | 功能 → ToolsNet.Feature.ID |
| 2 | `ADReference` | nvarchar(255) | 否 | PK | — |

#### `ToolsNet.Favourite`　｜　0 行（精确）　｜　6 列　｜　**空表**

**作用**：用户收藏的报表/视图，**0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ShortName` | nvarchar(15) | 否 |  | 名称 |
| 3 | `Description` | nvarchar(255) | 是 |  | 描述 |
| 4 | `ReportTypeID` | bigint | 是 |  | 报表类型 |
| 5 | `ColourClass` | nvarchar(30) | 否 |  | 配色类 |
| 6 | `Filter` | nvarchar(1000) | 否 |  | 筛选条件（JSON） |

#### `ToolsNet.EntityComment`　｜　0 行（精确）　｜　7 列　｜　**空表**

**作用**：实体通用评论（可挂到结果/事件/程序上），**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `CreatedBy` → `ToolsNet.UserBase.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `EntityTypeID` | bigint | 否 |  | 实体类型 → ACDC.EntityType.ID |
| 3 | `EntityReference` | bigint | 否 |  | 实体引用（表名+ID） |
| 4 | `CreatedBy` | bigint | 是 |  | 创建人 |
| 5 | `Reporter` | nvarchar(50) | 是 |  | 报告人 |
| 6 | `EntityCommentDateTime` | datetime | 否 |  | 评论时间 |
| 7 | `EntityCommentNote` | nvarchar(MAX) | 是 |  | 评论内容 |

#### `ToolsNet.DocumentBase`　｜　0 行（精确）　｜　6 列　｜　**空表**

**作用**：文档附件头表（文件名、类型、数据格式、作者、上传时间），**0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `DocumentName` | nvarchar(255) | 否 |  | 文档名 |
| 3 | `DocumentType` | nvarchar(50) | 否 |  | 文档类型 |
| 4 | `DocumentDataType` | nvarchar(255) | 否 |  | 文档数据格式 |
| 5 | `Author` | nvarchar(50) | 否 |  | 作者 |
| 6 | `UploadDateTime` | datetime | 否 |  | 时间 |

#### `ToolsNet.DocumentData`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：文档附件内容，**0 行**。

**主键**：`DocumentBaseID`（bigint）

**外键**：1 条 ｜ `DocumentBaseID` → `ToolsNet.DocumentBase.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `DocumentBaseID` | bigint | 否 | PK | 文档 → ToolsNet.DocumentBase.ID |
| 2 | `DocumentValues` | image | 是 |  | 文档内容 |

## 4.2 通知与推送（Notifying / PushMessage）

ToolsNet 的告警与报表推送框架：一套 `*Notifying`（规则头）+ `*Source`（触发源）+ `*Target`（接收目标）+ `Plan`（调度计划）的四段式结构，覆盖盒式分析、事件、NOK 趋势、未上报单元、程序变更、定时报表、SPC 状态报警、单元状态八类场景。**现场 31 张通知表全部 0 行、推送三表也全空**——邮件/短信/站内信通道从未配置。如果江淮需要「超差自动通知班长」，这套表结构是现成的，只需在 Web 端配规则。

#### `ToolsNet.NotifyingTarget`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：通知接收目标（邮件地址/短信号/Webhook），**0 行**。整套通知的落点，空了就说明通道未配。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `TargetType` | nvarchar(30) | 否 |  | 通知目标类型（邮件/短信/Webhook） |
| 3 | `TargetValue` | nvarchar(255) | 否 |  | 通知目标值（地址） |
| 4 | `Comment` | nvarchar(255) | 是 |  | 备注 |

#### `ToolsNet.BoxAnalysisNotifying`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：盒式分析（Box Analysis，箱线图离群分析）通知规则头。**0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Name` | nvarchar(255) | 否 |  | 名称 |
| 3 | `Comment` | nvarchar(255) | 是 |  | 备注 |

#### `ToolsNet.BoxAnalysisNotifyingSource`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：盒式分析通知的触发源（用户上下文）。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `BoxAnalysisNotifyingID` → `ToolsNet.BoxAnalysisNotifying.ID`；`UserContextID` → `ToolsNet.UserContext.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `BoxAnalysisNotifyingID` | bigint | 否 |  | 盒式分析规则 → ToolsNet.BoxAnalysisNotifying.ID |
| 3 | `UserContextID` | bigint | 否 |  | 用户上下文 → ToolsNet.UserContext.ID |

#### `ToolsNet.BoxAnalysisNotifyingTarget`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：盒式分析通知的接收目标。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `BoxAnalysisNotifyingID` → `ToolsNet.BoxAnalysisNotifying.ID`；`NotifyingTargetID` → `ToolsNet.NotifyingTarget.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `BoxAnalysisNotifyingID` | bigint | 否 |  | 盒式分析规则 → ToolsNet.BoxAnalysisNotifying.ID |
| 3 | `NotifyingTargetID` | bigint | 否 |  | 通知目标 → ToolsNet.NotifyingTarget.ID |

#### `ToolsNet.EventNotifying`　｜　0 行（精确）　｜　5 列　｜　**空表**

**作用**：事件通知规则（按结构路径 + 结构名筛选）。**0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Name` | nvarchar(255) | 否 |  | 名称 |
| 3 | `Comment` | nvarchar(255) | 是 |  | 备注 |
| 4 | `StructurePath` | nvarchar(1000) | 是 |  | 结构路径（产线/工位树） |
| 5 | `StructureName` | nvarchar(255) | 是 |  | 结构节点名 |

#### `ToolsNet.EventNotifyingSource`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：事件通知的事件代码源。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `EventNotifyingID` → `ToolsNet.EventNotifying.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `EventNotifyingID` | bigint | 否 |  | 事件通知规则 → ToolsNet.EventNotifying.ID |
| 3 | `EventCodeID` | bigint | 否 |  | EventCode 标识（无显式外键约束） |

#### `ToolsNet.EventNotifyingTarget`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：事件通知的接收目标。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `EventNotifyingID` → `ToolsNet.EventNotifying.ID`；`NotifyingTargetID` → `ToolsNet.NotifyingTarget.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `EventNotifyingID` | bigint | 否 |  | 事件通知规则 → ToolsNet.EventNotifying.ID |
| 3 | `NotifyingTargetID` | bigint | 否 |  | 通知目标 → ToolsNet.NotifyingTarget.ID |

#### `ToolsNet.NokTrendNotifying`　｜　0 行（精确）　｜　8 列　｜　**空表**

**作用**：NOK 趋势通知（连续多少条 NOK 触发），**0 行**。`NotifyingLimit`/`ConsecutiveNotifyingLimit` 是阈值。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Name` | nvarchar(255) | 否 |  | 名称 |
| 3 | `Comment` | nvarchar(255) | 是 |  | 备注 |
| 4 | `StructurePath` | nvarchar(1000) | 是 |  | 结构路径（产线/工位树） |
| 5 | `StructureName` | nvarchar(255) | 是 |  | 结构节点名 |
| 6 | `NotifyingLimit` | int | 是 |  | 触发阈值 |
| 7 | `Intervall` | int | 是 |  | 检查间隔 |
| 8 | `ConsecutiveNotifyingLimit` | int | 是 |  | 连续触发阈值 |

#### `ToolsNet.NokTrendNotifyingSource`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：NOK 趋势通知的程序源。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `NokTrendNotifyingID` → `ToolsNet.NokTrendNotifying.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `NokTrendNotifyingID` | bigint | 否 |  | NOK 趋势规则 → ToolsNet.NokTrendNotifying.ID |
| 3 | `ProgramID` | bigint | 否 |  | Program 标识（无显式外键约束） |
| 4 | `ExtraInformation` | nvarchar(MAX) | 是 |  | — |

#### `ToolsNet.NokTrendNotifyingTarget`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：NOK 趋势通知接收目标。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `NokTrendNotifyingID` → `ToolsNet.NokTrendNotifying.ID`；`NotifyingTargetID` → `ToolsNet.NotifyingTarget.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `NokTrendNotifyingID` | bigint | 否 |  | NOK 趋势规则 → ToolsNet.NokTrendNotifying.ID |
| 3 | `NotifyingTargetID` | bigint | 否 |  | 通知目标 → ToolsNet.NotifyingTarget.ID |

#### `ToolsNet.NonRptUnitNotifying`　｜　0 行（精确）　｜　5 列　｜　**空表**

**作用**：单元未上报通知（某单元在计划时段内没有数据）。**0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Name` | nvarchar(255) | 否 |  | 名称 |
| 3 | `Comment` | nvarchar(255) | 是 |  | 备注 |
| 4 | `StructurePath` | nvarchar(1000) | 是 |  | 结构路径（产线/工位树） |
| 5 | `StructureName` | nvarchar(255) | 是 |  | 结构节点名 |

#### `ToolsNet.NonRptUnitNotifyingPlan`　｜　0 行（精确）　｜　6 列　｜　**空表**

**作用**：未上报通知的时段计划（周几、起止时刻、未上报阈值）。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `NonRptUnitNotifyingID` → `ToolsNet.NonRptUnitNotifying.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `NonRptUnitNotifyingID` | bigint | 否 |  | 未上报规则 → ToolsNet.NonRptUnitNotifying.ID |
| 3 | `DayOfWeek` | int | 否 |  | 星期几 |
| 4 | `StartTime` | int | 否 |  | 开始时间/起点 |
| 5 | `EndTime` | int | 否 |  | 结束时间/终点 |
| 6 | `NonReportedThreshold` | int | 否 |  | 未上报判定阈值 |

#### `ToolsNet.NonRptUnitNotifyingTarget`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：未上报通知接收目标。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `NonRptUnitNotifyingID` → `ToolsNet.NonRptUnitNotifying.ID`；`NotifyingTargetID` → `ToolsNet.NotifyingTarget.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `NonRptUnitNotifyingID` | bigint | 否 |  | 未上报规则 → ToolsNet.NonRptUnitNotifying.ID |
| 3 | `NotifyingTargetID` | bigint | 否 |  | 通知目标 → ToolsNet.NotifyingTarget.ID |

#### `ToolsNet.ProgramChangeNotifying`　｜　0 行（精确）　｜　5 列　｜　**空表**

**作用**：程序变更通知（程序被改动时告警）。**0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Name` | nvarchar(255) | 否 |  | 名称 |
| 3 | `Comment` | nvarchar(255) | 是 |  | 备注 |
| 4 | `StructurePath` | nvarchar(1000) | 是 |  | 结构路径（产线/工位树） |
| 5 | `StructureName` | nvarchar(255) | 是 |  | 结构节点名 |

#### `ToolsNet.ProgramChangeNotifyingSource`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：程序变更通知的排除程序列表。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `ProgramChangeNotifyingID` → `ToolsNet.ProgramChangeNotifying.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ProgramChangeNotifyingID` | bigint | 否 |  | 程序变更规则 → ToolsNet.ProgramChangeNotifying.ID |
| 3 | `ExcludedProgramID` | bigint | 否 |  | 排除的程序 → ACDC.Program.ID |

#### `ToolsNet.ProgramChangeNotifyingTarget`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：程序变更通知接收目标。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `NotifyingTargetID` → `ToolsNet.NotifyingTarget.ID`；`ProgramChangeNotifyingID` → `ToolsNet.ProgramChangeNotifying.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ProgramChangeNotifyingID` | bigint | 否 |  | 程序变更规则 → ToolsNet.ProgramChangeNotifying.ID |
| 3 | `NotifyingTargetID` | bigint | 否 |  | 通知目标 → ToolsNet.NotifyingTarget.ID |

#### `ToolsNet.ScheduledReportNotifying`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：定时报表通知规则。**0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Name` | nvarchar(255) | 否 |  | 名称 |
| 3 | `Comment` | nvarchar(255) | 是 |  | 备注 |

#### `ToolsNet.ScheduledReportNotifyingPlan`　｜　0 行（精确）　｜　5 列　｜　**空表**

**作用**：定时报表调度（起始时间、小时频率、上次执行）。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `ScheduledReportNotifyingID` → `ToolsNet.ScheduledReportNotifying.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ScheduledReportNotifyingID` | bigint | 否 |  | 定时报表规则 → ToolsNet.ScheduledReportNotifying.ID |
| 3 | `StartDateTime` | datetime | 否 |  | 起始时间 |
| 4 | `HourFrequence` | int | 否 |  | 执行频率（小时） |
| 5 | `LatestExecutionDateTime` | datetime | 是 |  | 上次执行时间 |

#### `ToolsNet.ScheduledReportNotifyingSource`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：定时报表的数据源（用户上下文）。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `ScheduledReportNotifyingID` → `ToolsNet.ScheduledReportNotifying.ID`；`UserContextID` → `ToolsNet.UserContext.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ScheduledReportNotifyingID` | bigint | 否 |  | 定时报表规则 → ToolsNet.ScheduledReportNotifying.ID |
| 3 | `UserContextID` | bigint | 否 |  | 用户上下文 → ToolsNet.UserContext.ID |

#### `ToolsNet.ScheduledReportNotifyingTarget`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：定时报表接收目标。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `NotifyingTargetID` → `ToolsNet.NotifyingTarget.ID`；`ScheduledReportNotifyingID` → `ToolsNet.ScheduledReportNotifying.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ScheduledReportNotifyingID` | bigint | 否 |  | 定时报表规则 → ToolsNet.ScheduledReportNotifying.ID |
| 3 | `NotifyingTargetID` | bigint | 否 |  | 通知目标 → ToolsNet.NotifyingTarget.ID |

#### `ToolsNet.SumSchedReportNotifying`　｜　0 行（精确）　｜　5 列　｜　**空表**

**作用**：汇总定时报表通知。**0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Name` | nvarchar(255) | 否 |  | 名称 |
| 3 | `Comment` | nvarchar(255) | 是 |  | 备注 |
| 4 | `StructurePath` | nvarchar(1000) | 是 |  | 结构路径（产线/工位树） |
| 5 | `StructureName` | nvarchar(255) | 是 |  | 结构节点名 |

#### `ToolsNet.SumSchedReportNotifyingPlan`　｜　0 行（精确）　｜　5 列　｜　**空表**

**作用**：汇总报表调度计划。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `SumSchedReportNotifyingID` → `ToolsNet.SumSchedReportNotifying.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `SumSchedReportNotifyingID` | bigint | 否 |  | 汇总报表规则 → ToolsNet.SumSchedReportNotifying.ID |
| 3 | `StartDateTime` | datetime | 否 |  | 起始时间 |
| 4 | `HourFrequence` | int | 否 |  | 执行频率（小时） |
| 5 | `LatestExecutionDateTime` | datetime | 是 |  | 上次执行时间 |

#### `ToolsNet.SumSchedReportNotifyingSource`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：汇总报表来源（通知类型 + 规则引用）。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `SumSchedReportNotifyingID` → `ToolsNet.SumSchedReportNotifying.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `SumSchedReportNotifyingID` | bigint | 否 |  | 汇总报表规则 → ToolsNet.SumSchedReportNotifying.ID |
| 3 | `NotifyingType` | int | 否 |  | 通知类型 |
| 4 | `REF_NotifyingRuleID` | bigint | 否 |  | 引用的通知规则 ID |

#### `ToolsNet.SumSchedReportNotifyingTarget`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：汇总报表接收目标。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `NotifyingTargetID` → `ToolsNet.NotifyingTarget.ID`；`SumSchedReportNotifyingID` → `ToolsNet.SumSchedReportNotifying.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `SumSchedReportNotifyingID` | bigint | 否 |  | 汇总报表规则 → ToolsNet.SumSchedReportNotifying.ID |
| 3 | `NotifyingTargetID` | bigint | 否 |  | 通知目标 → ToolsNet.NotifyingTarget.ID |

#### `ToolsNet.UnitsStateNotifying`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：单元状态通知（在线/离线变化）。**0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Name` | nvarchar(255) | 否 |  | 名称 |
| 3 | `Comment` | nvarchar(255) | 是 |  | 备注 |

#### `ToolsNet.UnitsStateNotifyingTarget`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：单元状态通知接收目标。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `NotifyingTargetID` → `ToolsNet.NotifyingTarget.ID`；`UnitsStateNotifyingID` → `ToolsNet.UnitsStateNotifying.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `UnitsStateNotifyingID` | bigint | 否 |  | 单元状态规则 → ToolsNet.UnitsStateNotifying.ID |
| 3 | `NotifyingTargetID` | bigint | 否 |  | 通知目标 → ToolsNet.NotifyingTarget.ID |

#### `ToolsNet.StatusAlarmNotifying`　｜　0 行（精确）　｜　6 列　｜　**空表**

**作用**：状态报警通知（按 `ResultStatusTypeID` 触发）。**0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `Name` | nvarchar(255) | 否 |  | 名称 |
| 3 | `Comment` | nvarchar(255) | 是 |  | 备注 |
| 4 | `StructurePath` | nvarchar(1000) | 是 |  | 结构路径（产线/工位树） |
| 5 | `StructureName` | nvarchar(255) | 是 |  | 结构节点名 |
| 6 | `ResultStatusTypeID` | bigint | 否 |  | ResultStatusType 标识（无显式外键约束） |

#### `ToolsNet.StatusAlarmNotifyingSource`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：状态报警的 SPC 控制限来源。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `StatusAlarmNotifyingID` → `ToolsNet.StatusAlarmNotifying.ID`；`StatusAlarmNotifyingSpcLimitID` → `ToolsNet.StatusAlarmNotifyingSpcLimit.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `StatusAlarmNotifyingID` | bigint | 否 |  | 状态报警规则 → ToolsNet.StatusAlarmNotifying.ID |
| 4 | `StatusAlarmNotifyingSpcLimitID` | bigint | 是 |  | 报警侧 SPC 控制限 → ToolsNet.StatusAlarmNotifyingSpcLimit.ID |

#### `ToolsNet.StatusAlarmNotifyingTarget`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：状态报警接收目标。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：2 条 ｜ `NotifyingTargetID` → `ToolsNet.NotifyingTarget.ID`；`StatusAlarmNotifyingID` → `ToolsNet.StatusAlarmNotifying.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `StatusAlarmNotifyingID` | bigint | 否 |  | 状态报警规则 → ToolsNet.StatusAlarmNotifying.ID |
| 3 | `NotifyingTargetID` | bigint | 否 |  | 通知目标 → ToolsNet.NotifyingTarget.ID |

#### `ToolsNet.StatusAlarmNotifyingSpcLimit`　｜　0 行（精确）　｜　18 列　｜　**空表**

**作用**：报警侧 SPC 控制限（主/次双指标，各 Xbar/Range 的 LCL/UCL + CheckFlag），18 列。**与 `ACDC.SPCLimits` 是两套配置**：这张给报警用，`ACDC.SPCLimits` 给控制图用。**现场 0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ProgramID` | bigint | 否 |  | Program 标识（无显式外键约束） |
| 3 | `GroupSize` | int | 否 |  | 子组大小（Xbar-R 每组样本数） |
| 4 | `MainXBarLCL` | float | 是 |  | 主指标 Xbar 控制下限 |
| 5 | `MainXBarUCL` | float | 是 |  | 主指标 Xbar 控制上限 |
| 6 | `MainRangeLCL` | float | 是 |  | 主指标极差控制下限 |
| 7 | `MainRangeUCL` | float | 是 |  | 主指标极差控制上限 |
| 8 | `MainXBarCheckFlag` | int | 否 |  | 是否启用主指标 Xbar 判异 |
| 9 | `MainRangeCheckFlag` | int | 否 |  | 是否启用主指标极差判异 |
| 10 | `SecondaryXBarLCL` | float | 是 |  | 次指标 Xbar 控制下限 |
| 11 | `SecondaryXBarUCL` | float | 是 |  | 次指标 Xbar 控制上限 |
| 12 | `SecondaryRangeLCL` | float | 是 |  | 次指标极差控制下限 |
| 13 | `SecondaryRangeUCL` | float | 是 |  | 次指标极差控制上限 |
| 14 | `SecondaryXBarCheckFlag` | int | 否 |  | 是否启用次指标 Xbar 判异 |
| 15 | `SecondaryRangeCheckFlag` | int | 否 |  | 是否启用次指标极差判异 |
| 16 | `MainValueTypeID` | int | 否 |  | 主指标值类型（扭矩/角度） |
| 17 | `SecondaryValueTypeID` | int | 否 |  | 次指标值类型 |
| 18 | `UpdatedDateTime` | datetime | 否 |  | 最后更新时间 |

#### `ToolsNet.StatusAlarmNotifyingSpcAlarm`　｜　0 行（精确）　｜　12 列　｜　**空表**

**作用**：报警侧 SPC 报警快照（主/次指标均值、平均次数、最后结果、螺栓号），12 列。**0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `UnitID` | bigint | 否 |  | Unit 标识（无显式外键约束） |
| 3 | `ProgramID` | bigint | 否 |  | Program 标识（无显式外键约束） |
| 4 | `PositionID` | bigint | 否 |  | Position 标识（无显式外键约束） |
| 5 | `MainXBarAverage` | float | 否 |  | 主指标 Xbar 均值 |
| 6 | `SecondaryXBarAverage` | float | 否 |  | 次指标 Xbar 均值 |
| 7 | `MainRangeAverage` | float | 否 |  | 主指标极差均值 |
| 8 | `SecondaryRangeAverage` | float | 否 |  | 次指标极差均值 |
| 9 | `AverageCount` | bigint | 否 |  | 参与均值的样本数 |
| 10 | `LastResultID` | bigint | 否 |  | 最后一条结果 → ACDC.Result.ID |
| 11 | `BoltNumber` | int | 是 |  | 螺栓号 |
| 12 | `BoltName` | nvarchar(50) | 是 |  | 螺栓名 |

#### `ToolsNet.PushMessage`　｜　0 行（精确）　｜　6 列　｜　**空表**

**作用**：站内推送消息头（类型、来源、是否全局），**0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `IsGlobal` | bit | 否 |  | 是否全局消息 |
| 3 | `CreatedDate` | datetime | 否 |  | 创建时间 |
| 4 | `PushMessageType` | varchar(50) | 否 |  | 推送消息类型 |
| 5 | `SourceID` | bigint | 是 |  | 来源 ID |
| 6 | `SourceName` | nvarchar(255) | 是 |  | 来源名称 |

#### `ToolsNet.PushMessageData`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：推送消息内容，**0 行**。

**主键**：`PushMessageID`（bigint）

**外键**：1 条 ｜ `PushMessageID` → `ToolsNet.PushMessage.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `PushMessageID` | bigint | 否 | PK | 推送消息 → ToolsNet.PushMessage.ID |
| 2 | `MessageContent` | nvarchar(MAX) | 是 |  | 消息内容 |

#### `ToolsNet.PushMessageToUser`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：推送消息↔用户已读状态，**0 行**。

**主键**：`PushMessageID`（bigint） + `UserID`（bigint）

**外键**：2 条 ｜ `PushMessageID` → `ToolsNet.PushMessage.ID`；`UserID` → `ToolsNet.UserBase.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `PushMessageID` | bigint | 否 | PK | 推送消息 → ToolsNet.PushMessage.ID |
| 2 | `UserID` | bigint | 否 | PK | 用户 → ToolsNet.UserBase.ID |
| 3 | `ReadDate` | datetime | 是 |  | 已读时间 |

## 4.3 SPC 系数与规则引擎

`XbarRangeCoefficient` 是 Xbar-R 控制图的标准系数表（子组大小 n → A2/D3/D4），24 行覆盖 n=2..25，**这是随软件预置的常量表，有数据不代表 SPC 已启用**——真正的开关在 `ACDC.SPCLimits`（0 行）。`RuleBase`/`RuleGroup` 是规则引擎配置，ACDC 侧 96 行、ToolsNet 侧 42 行，样例是索引管理规则。

#### `ToolsNet.XbarRangeCoefficient`　｜　24 行（精确）　｜　4 列

**作用**：Xbar-R 控制图系数表，24 行（n=2..25）。`CoefficientA2` 用于算 Xbar 控制限（X̄±A2·R̄），`D3`/`D4` 用于算 Range 控制限（D3·R̄ / D4·R̄）。**软件预置常量，有数据≠SPC 已启用**。

**主键**：`GroupSize`（int）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `GroupSize` | int | 否 | PK | 子组大小（Xbar-R 每组样本数） |
| 2 | `CoefficientA2` | float | 否 |  | Xbar-R 系数 A2（算 Xbar 控制限） |
| 3 | `CoefficientD3` | float | 否 |  | Xbar-R 系数 D3（算极差下限） |
| 4 | `CoefficientD4` | float | 否 |  | Xbar-R 系数 D4（算极差上限） |

#### `ToolsNet.RuleBase`　｜　42 行（精确）　｜　7 列

**作用**：应用层规则引擎配置，42 行。结构与 ACDC 侧同名表一致。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `RuleGroupID` → `ToolsNet.RuleGroup.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `RuleGroupID` | bigint | 否 |  | 规则组 → RuleGroup.ID |
| 3 | `RuleSubGroupCode` | nvarchar(50) | 否 |  | 规则子组编码 |
| 4 | `RuleTypeCode` | nvarchar(50) | 否 |  | 规则类型编码 |
| 5 | `RuleTypeValue` | nvarchar(50) | 是 |  | 规则类型取值 |
| 6 | `RuleCode` | nvarchar(50) | 是 |  | 规则编码 |
| 7 | `RuleValue` | nvarchar(50) | 是 |  | 规则取值 |

#### `ToolsNet.RuleGroup`　｜　1 行（精确）　｜　3 列

**作用**：应用层规则组字典，1 行。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 自增主键 |
| 2 | `ShortDescription` | nvarchar(100) | 是 |  | 简称（界面显示） |
| 3 | `LanguageConstant` | nvarchar(100) | 是 |  | 多语言资源键（界面显示用，不含正文） |

## 4.4 运维与归档目标（ToolsNet 侧）

与 ACDC 侧同名的运维表在应用库里另有一份，记录的是**应用层任务**（报表缓存清理、文档清理、归档导出）。`ArchiveTarget` 在 ToolsNet 侧是归档目标的正式配置（带 `Active` 与 `LatestExportedIdentifiers`），现场 0 行，与 ACDC 侧 `ArchiveTarget` 空表一致 → 归档未启用。

#### `ToolsNet.SystemInfo`　｜　1 行（精确）　｜　7 列

**作用**：应用库标识，1 行。与 `ACDC.SystemInfo` 同结构，`PlantName` 同样是默认值 `ToolsNetPlant`。

**主键**：`DataBaseID`（uniqueidentifier）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `DataBaseID` | uniqueidentifier | 否 | PK | 数据库实例 GUID |
| 2 | `DataBaseType` | varchar(10) | 否 |  | 数据库类型（MSSQL） |
| 3 | `DataBaseVersion` | varchar(20) | 否 |  | 数据库引擎版本 |
| 4 | `ToolsNetDataBaseVersion` | int | 否 |  | ToolsNet 数据库结构版本号 |
| 5 | `ReleaseVersion` | varchar(50) | 否 |  | 软件发布版本（如 ACDC 3.1） |
| 6 | `PlantName` | nvarchar(50) | 否 |  | 工厂名（多工厂部署时区分实例） |
| 7 | `BatchLevel` | int | 是 |  | 批次层级 |

#### `ToolsNet.SystemInfoLog`　｜　28 行（精确）　｜　8 列

**作用**：应用库标识变更历史，28 行。

**主键**：无（堆表）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `DataBaseID` | uniqueidentifier | 否 |  | 数据库实例 GUID |
| 2 | `DataBaseType` | varchar(10) | 否 |  | 数据库类型（MSSQL） |
| 3 | `DataBaseVersion` | varchar(20) | 否 |  | 数据库引擎版本 |
| 4 | `ToolsNetDataBaseVersion` | int | 否 |  | ToolsNet 数据库结构版本号 |
| 5 | `ReleaseVersion` | varchar(50) | 否 |  | 软件发布版本（如 ACDC 3.1） |
| 6 | `PlantName` | nvarchar(50) | 否 |  | 工厂名（多工厂部署时区分实例） |
| 7 | `BatchLevel` | int | 是 |  | 批次层级 |
| 8 | `TimeStamp` | datetime | 是 |  | 时间戳（并发控制/行版本） |

#### `ToolsNet.MaintenanceLog`　｜　0 行（精确）　｜　7 列　｜　**空表**

**作用**：应用层数据维护日志。**0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `MaintenanceType` | varchar(50) | 否 |  | 维护类型（清理/归档/迁移） |
| 3 | `DaysToKeep` | int | 是 |  | 保留天数 |
| 4 | `StartTime` | datetime | 否 |  | 开始时间/起点 |
| 5 | `ErrorNumber` | int | 是 |  | 错误号（0 表示成功） |
| 6 | `ErrorInfo` | nvarchar(255) | 是 |  | 错误描述 |
| 7 | `ErrorTime` | datetime | 是 |  | 错误发生时间 |

#### `ToolsNet.MaintenanceResult`　｜　0 行（精确）　｜　7 列　｜　**空表**

**作用**：应用层维护结果明细。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `MaintenanceLogId` → `ToolsNet.MaintenanceLog.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `MaintenanceLogId` | bigint | 否 |  | 维护日志 → MaintenanceLog.ID |
| 3 | `TableName` | varchar(50) | 否 |  | 被处理的表名 |
| 4 | `StartTime` | datetime | 否 |  | 开始时间/起点 |
| 5 | `EndTime` | datetime | 否 |  | 结束时间/终点 |
| 6 | `DeletedRowCount` | bigint | 否 |  | 删除行数 |
| 7 | `Duration` | int | 否 |  | 耗时（秒） |

#### `ToolsNet.MigrationLog`　｜　0 行（精确）　｜　7 列　｜　**空表**

**作用**：应用层迁移日志。**0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `MigrationType` | varchar(255) | 否 |  | 迁移类型 |
| 3 | `StartTime` | datetime | 否 |  | 开始时间/起点 |
| 4 | `EndTime` | datetime | 是 |  | 结束时间/终点 |
| 5 | `ErrorNumber` | int | 是 |  | 错误号（0 表示成功） |
| 6 | `ErrorInfo` | nvarchar(1000) | 是 |  | 错误描述 |
| 7 | `ErrorTime` | datetime | 是 |  | 错误发生时间 |

#### `ToolsNet.MigrationLogDetail`　｜　0 行（精确）　｜　10 列　｜　**空表**

**作用**：应用层迁移明细。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `MigrationLogID` → `ToolsNet.MigrationLog.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `MigrationLogID` | bigint | 否 |  | 迁移日志 → MigrationLog.ID |
| 3 | `DataSetName` | varchar(255) | 否 |  | 数据集名（逻辑表组） |
| 4 | `StartTime` | datetime | 否 |  | 开始时间/起点 |
| 5 | `EndTime` | datetime | 是 |  | 结束时间/终点 |
| 6 | `InsertedRowCount` | bigint | 是 |  | 插入行数 |
| 7 | `UpdatedRowCount` | bigint | 是 |  | 更新行数 |
| 8 | `DeletedRowCount` | bigint | 是 |  | 删除行数 |
| 9 | `LatestID` | bigint | 是 |  | 已处理到的最大 ID（断点续做游标） |
| 10 | `Duration` | int | 是 |  | 耗时（秒） |

#### `ToolsNet.ServiceLog`　｜　0 行（精确）　｜　7 列　｜　**空表**

**作用**：工具维修服务记录（应用侧）。**0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ToolID` | bigint | 否 |  | Tool 标识（无显式外键约束） |
| 3 | `Category` | nvarchar(50) | 否 |  | 类别 |
| 4 | `Reporter` | nvarchar(50) | 否 |  | 报告人 |
| 5 | `ServiceLogDateTime` | datetime | 是 |  | 维修发生时间 |
| 6 | `ServiceLogInsertDateTime` | datetime | 是 |  | 维修记录入库时间 |
| 7 | `ServiceLogNote` | nvarchar(MAX) | 是 |  | 维修备注 |

#### `ToolsNet.ServiceLogToDocument`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：维修记录↔文档附件。**0 行**。

**主键**：`ServiceLogID`（bigint） + `DocumentBaseID`（bigint）

**外键**：2 条 ｜ `DocumentBaseID` → `ToolsNet.DocumentBase.ID`；`ServiceLogID` → `ToolsNet.ServiceLog.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ServiceLogID` | bigint | 否 | PK | 维修记录 → ServiceLog.ID |
| 2 | `DocumentBaseID` | bigint | 否 | PK | 文档 → ToolsNet.DocumentBase.ID |

#### `ToolsNet.ArchiveTarget`　｜　0 行（精确）　｜　7 列　｜　**空表**

**作用**：归档目标正式配置（连接信息、日期范围、已导出标识列表、是否启用），7 列。**0 行 → 归档未启用**。

**主键**：`TargetInfo`（nvarchar(255)）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `TargetInfo` | nvarchar(255) | 否 | PK | 归档目标连接信息 |
| 2 | `Start_YYYYMMDD` | int | 否 |  | 归档起始日期（YYYYMMDD） |
| 3 | `End_YYYYMMDD` | int | 否 |  | 归档截止日期（YYYYMMDD） |
| 4 | `ServiceConnectionInfo` | nvarchar(MAX) | 是 |  | 服务连接信息 |
| 5 | `LatestExportedIdentifiers` | nvarchar(MAX) | 是 |  | 已导出标识列表 |
| 6 | `Active` | bit | 否 |  | 是否启用/在线 |
| 7 | `Created` | datetime | 否 |  | 创建时间 |

# 5 TNDC_Legacy 旧系统兼容层

`TNDC_Legacy` 是 ToolsNet 接入老一代控制器（Power Focus 4000 / PowerMACS / OpenProtocol）时的**键映射层**。核心思路：老控制器只有「站号 + 程序号」「主轴号 + 程序号」这类局部坐标，需要先把它们翻译成 ToolsNet 的全局 `UnitID`/`ProgramID`，结果才能落进统一的 `Result` 表。现场这份映射**大部分是空的**：只有 `OpenProtocolUnitKeys`（8 行）、`OpenProtocolProgramKeys`（166 行）、`OpenProtocolResultConstraint`（46,972 行）有数据，`PF6000*`、`PowerFocus*`、`PowerMacs*` 全部 0 行——说明**现场没有接 PF4000/PowerMACS 老设备，联网方式统一走 OpenProtocol/PF6000 直连**。

#### `TNDC_Legacy.OpenProtocolUnitKeys`　｜　8 行（精确）　｜　5 列

**作用**：OpenProtocol 单元键映射，8 行：`SystemType` + `SystemNumber` + `StationNumber` → `UnitID`。**这是老控制器接入的唯一活跃通道**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `SystemType` | int | 是 |  | 系统类型编码 |
| 3 | `SystemNumber` | int | 是 |  | 系统号 |
| 4 | `StationNumber` | int | 是 |  | 站号 |
| 5 | `UnitID` | bigint | 否 |  | Unit 标识（无显式外键约束） |

#### `TNDC_Legacy.OpenProtocolProgramKeys`　｜　166 行（精确）　｜　5 列

**作用**：OpenProtocol 程序键映射，166 行：单元键 + `SpindleNumber` + `ProgramNumber` → `ProgramID`。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `OpenProtocolUnitKeysID` → `TNDC_Legacy.OpenProtocolUnitKeys.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `OpenProtocolUnitKeysID` | bigint | 否 |  | OpenProtocol 单元键 → TNDC_Legacy.OpenProtocolUnitKeys.ID |
| 3 | `SpindleNumber` | int | 是 |  | 主轴号 |
| 4 | `ProgramNumber` | int | 是 |  | 程序号 |
| 5 | `ProgramID` | bigint | 否 |  | Program 标识（无显式外键约束） |

#### `TNDC_Legacy.OpenProtocolResultConstraint`　｜　46,972 行（精确）　｜　4 列

**作用**：OpenProtocol 结果约束，46,972 行，4 列。记录（单元键 + 程序键 + 结果序号 + 结果时间）的唯一性约束，用于 OpenProtocol 上报时**防重复入库**——报文里没有全局 ID，只能靠这个三元组判重。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `OpenProtocolProgramKeysID` → `TNDC_Legacy.OpenProtocolProgramKeys.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `OpenProtocolProgramKeysID` | bigint | 否 |  | OpenProtocol 程序键 → TNDC_Legacy.OpenProtocolProgramKeys.ID |
| 3 | `ResultSequenceNumber` | bigint | 否 |  | 结果序号（单元内单调递增，用于断线续传） |
| 4 | `ResultDateTime` | datetime | 否 |  | 时间 |

#### `TNDC_Legacy.OpenProtocolEventConstraint`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：OpenProtocol 事件约束（防重）。**0 行**——这条链路未上送事件。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `OpenProtocolUnitKeysID` → `TNDC_Legacy.OpenProtocolUnitKeys.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `OpenProtocolUnitKeysID` | bigint | 否 |  | OpenProtocol 单元键 → TNDC_Legacy.OpenProtocolUnitKeys.ID |
| 3 | `EventSequenceNumber` | bigint | 否 |  | 事件序号（单元内单调递增，用于断线续传） |
| 4 | `EventDateTime` | datetime | 否 |  | 时间 |

#### `TNDC_Legacy.PF6000UnitKeys`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：PF6000 单元键：`SystemIdentifier` + `VirtualStationNumber` → `UnitID`。**0 行**。`VirtualStationNumber`（虚拟站号）是 PF6000 特有概念，就是之前问到过的字段。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `SystemIdentifier` | uniqueidentifier | 否 |  | 系统标识（PF6000 用） |
| 3 | `VirtualStationNumber` | bigint | 否 |  | 虚拟站号（PF6000 特有，一台控制器内的逻辑站） |
| 4 | `UnitID` | bigint | 否 |  | Unit 标识（无显式外键约束） |

#### `TNDC_Legacy.PF6000ProgramKeys`　｜　0 行（精确）　｜　5 列　｜　**空表**

**作用**：PF6000 程序键：程序 GUID + 单元键 → `ProgramID`。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `PF6000UnitKeysID` → `TNDC_Legacy.PF6000UnitKeys.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ProgramID` | bigint | 否 |  | Program 标识（无显式外键约束） |
| 3 | `PF6000UnitKeysID` | bigint | 否 |  | PF6000 单元键 → TNDC_Legacy.PF6000UnitKeys.ID |
| 4 | `ProgramGuid` | uniqueidentifier | 否 |  | 程序 GUID（PF6000 用） |
| 5 | `ProgramTypeID` | bigint | 否 |  | ProgramType 标识（无显式外键约束） |

#### `TNDC_Legacy.PF6000ProgramVersion`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：PF6000 程序版本（GUID 形式）。**0 行**。

**主键**：`ProgramID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ProgramID` | bigint | 否 | PK | Program 标识（无显式外键约束） |
| 2 | `ProgramGuid` | uniqueidentifier | 否 |  | 程序 GUID（PF6000 用） |
| 3 | `ProgramVersion` | uniqueidentifier | 否 |  | 程序版本号 |

#### `TNDC_Legacy.PF6000ResultConstraint`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：PF6000 结果约束（按 `ResultIdentity` 防重）。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `PF6000ProgramKeysID` → `TNDC_Legacy.PF6000ProgramKeys.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `PF6000ProgramKeysID` | bigint | 否 |  | PF6000 程序键 → TNDC_Legacy.PF6000ProgramKeys.ID |
| 3 | `ResultIdentity` | bigint | 否 |  | 结果标识（PF6000 防重用） |
| 4 | `ResultDateTime` | datetime | 否 |  | 时间 |

#### `TNDC_Legacy.PF6000EventConstraint`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：PF6000 事件约束（按 `EventIdentity` 防重）。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `PF6000UnitKeysID` → `TNDC_Legacy.PF6000UnitKeys.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `PF6000UnitKeysID` | bigint | 否 |  | PF6000 单元键 → TNDC_Legacy.PF6000UnitKeys.ID |
| 3 | `EventIdentity` | bigint | 否 |  | 事件标识（PF6000 防重用） |
| 4 | `EventDateTime` | datetime | 否 |  | 时间 |

#### `TNDC_Legacy.PowerFocusUnitKeys`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：PF4000 单元键：`StationIPAddress` → `UnitID`。**0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `StationIPAddress` | varchar(15) | 否 |  | 站 IP 地址 |
| 3 | `UnitID` | bigint | 否 |  | Unit 标识（无显式外键约束） |

#### `TNDC_Legacy.PowerFocusProgramKeys`　｜　0 行（精确）　｜　6 列　｜　**空表**

**作用**：PF4000 程序键：单元键 + `ProgramNumber` + `SpindleNumber` → `ProgramID`。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `PowerFocusUnitKeysID` → `TNDC_Legacy.PowerFocusUnitKeys.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `PowerFocusUnitKeysID` | bigint | 否 |  | PF4000 单元键 → TNDC_Legacy.PowerFocusUnitKeys.ID |
| 3 | `ProgramNumber` | int | 是 |  | 程序号 |
| 4 | `SpindleNumber` | int | 是 |  | 主轴号 |
| 5 | `ProgramId` | bigint | 否 |  | 程序 ID（旧系统内编号） |
| 6 | `ProgramTypeID` | bigint | 否 |  | ProgramType 标识（无显式外键约束） |

#### `TNDC_Legacy.PowerFocusProgramVersion`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：PF4000 程序版本（Unix 时间戳形式）。**0 行**。

**主键**：`ProgramID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ProgramID` | bigint | 否 | PK | Program 标识（无显式外键约束） |
| 2 | `ProgramVersion` | int | 否 |  | 程序版本号 |

#### `TNDC_Legacy.PowerFocusProgramParameter`　｜　0 行（精确）　｜　6 列　｜　**空表**

**作用**：PF4000 程序参数（三列值：String/Integer/Float）。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：4 条 ｜ `PowerFocusParameterTypeID` → `TNDC_Legacy.PowerFocusProgramEnumLookup.PowerFocusProgramParameterTypeID`；`ValueInteger` → `TNDC_Legacy.PowerFocusProgramEnumLookup.ItemValue`；`PowerFocusParameterTypeID` → `TNDC_Legacy.PowerFocusProgramParameterType.ID`；`ProgramID` → `TNDC_Legacy.PowerFocusProgramVersion.ProgramID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ProgramID` | bigint | 否 |  | → `TNDC_Legacy.PowerFocusProgramVersion.ProgramID` |
| 3 | `PowerFocusParameterTypeID` | bigint | 否 |  | PF4000 参数类型 → PowerFocusProgramParameterType.ID |
| 4 | `ValueString` | nvarchar(50) | 是 |  | 参数值（文本） |
| 5 | `ValueInteger` | int | 是 |  | 参数值（整数） |
| 6 | `ValueFloat` | float | 是 |  | 参数值（浮点） |

#### `TNDC_Legacy.PowerFocusProgramParameterType`　｜　225 行（精确）　｜　6 列

**作用**：PF4000 参数类型字典，225 行。**表有数据但参数表为空**，字典随软件预置。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `ExternalId` | bigint | 否 |  | 外部系统编号 |
| 3 | `ParameterDataType` | nvarchar(50) | 否 |  | 参数数据类型 |
| 4 | `ParameterGroupingId` | bigint | 否 |  | 参数分组 → ParameterGrouping.ID |
| 5 | `SortOrder` | int | 否 |  | 排序号 |
| 6 | `LanguageConstant` | nvarchar(100) | 是 |  | 多语言资源键（界面显示用，不含正文） |

#### `TNDC_Legacy.PowerFocusProgramEnumLookup`　｜　101 行（精确）　｜　4 列

**作用**：PF4000 枚举值翻译表，101 行。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `PowerFocusProgramParameterTypeID` | bigint | 否 |  | PowerFocusProgramParameterType 标识（无显式外键约束） |
| 3 | `ItemValue` | int | 否 |  | 参数值 |
| 4 | `LanguageConstant` | nvarchar(100) | 是 |  | 多语言资源键（界面显示用，不含正文） |

#### `TNDC_Legacy.PowerFocusResultConstraint`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：PF4000 结果约束（按结果序号防重）。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `PowerFocusProgramKeysID` → `TNDC_Legacy.PowerFocusProgramKeys.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `PowerFocusProgramKeysID` | bigint | 否 |  | PF4000 程序键 → TNDC_Legacy.PowerFocusProgramKeys.ID |
| 3 | `ResultSequenceNumber` | bigint | 否 |  | 结果序号（单元内单调递增，用于断线续传） |
| 4 | `ResultDateTime` | datetime | 否 |  | 时间 |

#### `TNDC_Legacy.PowerFocusEventConstraint`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：PF4000 事件约束。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `PowerFocusUnitKeysID` → `TNDC_Legacy.PowerFocusUnitKeys.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `PowerFocusUnitKeysID` | bigint | 否 |  | PF4000 单元键 → TNDC_Legacy.PowerFocusUnitKeys.ID |
| 3 | `EventSequenceNumber` | bigint | 否 |  | 事件序号（单元内单调递增，用于断线续传） |
| 4 | `EventDateTime` | datetime | 否 |  | 时间 |

#### `TNDC_Legacy.PowerFocusTool`　｜　0 行（精确）　｜　26 列　｜　**空表**

**作用**：PF4000 工具表，26 列（比 `ACDC.Tool` 多温度、超温计数、维修指示等老字段）。**0 行**，已被 `ACDC.Tool` 取代。

**主键**：`ToolID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ToolID` | bigint | 否 | PK | Tool 标识（无显式外键约束） |
| 2 | `ToolType` | smallint | 否 |  | 工具类型（旧系统编码） |
| 3 | `ArticleNumber` | nvarchar(25) | 否 |  | 物料号 |
| 4 | `SerialNumber` | nvarchar(15) | 否 |  | 硬件序列号 |
| 5 | `MotorSize` | int | 是 |  | — |
| 6 | `GearRatio` | float | 否 |  | — |
| 7 | `MaxTorque` | float | 否 |  | — |
| 8 | `Usage` | smallint | 否 |  | 使用计数 |
| 9 | `FullSpeed` | float | 是 |  | — |
| 10 | `ProductionDate` | datetime | 是 |  | 生产日期 |
| 11 | `ModelType` | nvarchar(25) | 是 |  | 型号 |
| 12 | `AppCodeVersion` | nvarchar(25) | 是 |  | 应用代码版本 |
| 13 | `BootCodeVersion` | nvarchar(25) | 是 |  | 引导代码版本 |
| 14 | `TempLimit` | float | 是 |  | 温度上限 |
| 15 | `CountOverTemp` | int | 是 |  | 超温次数 |
| 16 | `TempPeak` | float | 是 |  | 峰值温度 |
| 17 | `UseOpenEnd` | smallint | 是 |  | 是否使用开口端策略 |
| 18 | `TightCount` | int | 否 |  | 拧紧次数 |
| 19 | `ServIndicator` | smallint | 是 |  | 保养指示 |
| 20 | `ServTightCount` | int | 是 |  | 距上次保养的拧紧次数 |
| 21 | `ServInterval` | int | 是 |  | 保养间隔 |
| 22 | `ServDate` | datetime | 是 |  | 保养日期 |
| 23 | `CaliValue` | float | 是 |  | 标定值 |
| 24 | `CaliDate` | datetime | 是 |  | 标定日期 |
| 25 | `CaliNormalValue` | float | 是 |  | 标定归一值 |
| 26 | `UpdateDateTime` | datetime | 否 |  | 更新时间 |

#### `TNDC_Legacy.PowerMacsUnitKeys`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：PowerMACS 单元键：系统 IP + 站号 → `UnitID`。**0 行**。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `SystemIPAddress` | varchar(15) | 否 |  | 系统 IP 地址 |
| 3 | `StationNumber` | int | 是 |  | 站号 |
| 4 | `UnitID` | bigint | 否 |  | Unit 标识（无显式外键约束） |

#### `TNDC_Legacy.PowerMacsProgramKeys`　｜　0 行（精确）　｜　6 列　｜　**空表**

**作用**：PowerMACS 程序键：单元键 + 程序名 + 主轴号 + 螺栓号 → `ProgramID`。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `PowerMacsUnitKeysID` → `TNDC_Legacy.PowerMacsUnitKeys.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `PowerMacsUnitKeysID` | bigint | 否 |  | PowerMACS 单元键 → TNDC_Legacy.PowerMacsUnitKeys.ID |
| 3 | `ProgramName` | varchar(22) | 是 |  | 程序名 |
| 4 | `SpindleNumber` | int | 是 |  | 主轴号 |
| 5 | `BoltNumber` | int | 是 |  | 螺栓号 |
| 6 | `ProgramID` | bigint | 否 |  | Program 标识（无显式外键约束） |

#### `TNDC_Legacy.PowerMacsProgramVersion`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：PowerMACS 程序版本（含 `ProgramData` JSON）。**0 行**。

**主键**：`ProgramID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ProgramID` | bigint | 否 | PK | Program 标识（无显式外键约束） |
| 2 | `ProgramVersion` | uniqueidentifier | 否 |  | 程序版本号 |
| 3 | `ProgramData` | image | 是 |  | 程序附加数据（JSON） |

#### `TNDC_Legacy.PowerMacsResultConstraint`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：PowerMACS 结果约束。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `PowerMacsProgramKeysID` → `TNDC_Legacy.PowerMacsProgramKeys.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `PowerMacsProgramKeysID` | bigint | 否 |  | PowerMACS 程序键 → TNDC_Legacy.PowerMacsProgramKeys.ID |
| 3 | `ResultSequenceNumber` | bigint | 否 |  | 结果序号（单元内单调递增，用于断线续传） |
| 4 | `ResultDateTime` | datetime | 否 |  | 时间 |

#### `TNDC_Legacy.PowerMacsEventConstraint`　｜　0 行（精确）　｜　4 列　｜　**空表**

**作用**：PowerMACS 事件约束。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `PowerMacsKeysID` → `TNDC_Legacy.PowerMacsUnitKeys.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `PowerMacsKeysID` | bigint | 否 |  | PowerMACS 键 → PowerMacsUnitKeys.ID |
| 3 | `EventSequenceNumber` | bigint | 否 |  | 事件序号（单元内单调递增，用于断线续传） |
| 4 | `EventDateTime` | datetime | 否 |  | 时间 |

#### `TNDC_Legacy.PowerMacsRCWithDataHold`　｜　0 行（精确）　｜　2 列　｜　**空表**

**作用**：PowerMACS 结果的数据保持标记。**0 行**。

**主键**：`PowerMacsResultConstraintID`（bigint） + `DataHoldIdentifier`（int）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `PowerMacsResultConstraintID` | bigint | 否 | PK | PowerMacsResultConstraint 标识（无显式外键约束） |
| 2 | `DataHoldIdentifier` | int | 否 | PK | 数据保持批次标识 |

#### `TNDC_Legacy.MaintenanceLog`　｜　106 行（精确）　｜　7 列

**作用**：兼容层数据维护日志，106 行。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `MaintenanceType` | varchar(50) | 否 |  | 维护类型（清理/归档/迁移） |
| 3 | `DaysToKeep` | int | 是 |  | 保留天数 |
| 4 | `StartTime` | datetime | 否 |  | 开始时间/起点 |
| 5 | `ErrorNumber` | int | 是 |  | 错误号（0 表示成功） |
| 6 | `ErrorInfo` | nvarchar(255) | 是 |  | 错误描述 |
| 7 | `ErrorTime` | datetime | 是 |  | 错误发生时间 |

#### `TNDC_Legacy.MaintenanceResult`　｜　4,664 行（精确）　｜　7 列

**作用**：兼容层维护明细，4664 行。**行数比 ACDC 侧还多**，说明历史清理主要动的是这些旧键表。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `MaintenanceLogId` → `TNDC_Legacy.MaintenanceLog.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `MaintenanceLogId` | bigint | 否 |  | 维护日志 → MaintenanceLog.ID |
| 3 | `TableName` | varchar(50) | 否 |  | 被处理的表名 |
| 4 | `StartTime` | datetime | 否 |  | 开始时间/起点 |
| 5 | `EndTime` | datetime | 否 |  | 结束时间/终点 |
| 6 | `DeletedRowCount` | bigint | 否 |  | 删除行数 |
| 7 | `Duration` | int | 否 |  | 耗时（秒） |

#### `TNDC_Legacy.MigrationLog`　｜　7 行（精确）　｜　7 列

**作用**：兼容层迁移日志，7 行。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `MigrationType` | varchar(255) | 否 |  | 迁移类型 |
| 3 | `StartTime` | datetime | 否 |  | 开始时间/起点 |
| 4 | `EndTime` | datetime | 是 |  | 结束时间/终点 |
| 5 | `ErrorNumber` | int | 是 |  | 错误号（0 表示成功） |
| 6 | `ErrorInfo` | nvarchar(1000) | 是 |  | 错误描述 |
| 7 | `ErrorTime` | datetime | 是 |  | 错误发生时间 |

#### `TNDC_Legacy.MigrationLogDetail`　｜　10 行（精确）　｜　10 列

**作用**：兼容层迁移明细，10 行。

**主键**：`ID`（bigint，自增）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `MigrationLogID` | bigint | 否 |  | 迁移日志 → MigrationLog.ID |
| 3 | `DataSetName` | varchar(255) | 否 |  | 数据集名（逻辑表组） |
| 4 | `StartTime` | datetime | 否 |  | 开始时间/起点 |
| 5 | `EndTime` | datetime | 是 |  | 结束时间/终点 |
| 6 | `InsertedRowCount` | bigint | 是 |  | 插入行数 |
| 7 | `UpdatedRowCount` | bigint | 是 |  | 更新行数 |
| 8 | `DeletedRowCount` | bigint | 是 |  | 删除行数 |
| 9 | `LatestID` | bigint | 是 |  | 已处理到的最大 ID（断点续做游标） |
| 10 | `Duration` | int | 是 |  | 耗时（秒） |

#### `TNDC_Legacy.SystemInfo`　｜　1 行（精确）　｜　7 列

**作用**：兼容层标识，1 行。

**主键**：`DataBaseID`（uniqueidentifier）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `DataBaseID` | uniqueidentifier | 否 | PK | 数据库实例 GUID |
| 2 | `DataBaseType` | varchar(10) | 否 |  | 数据库类型（MSSQL） |
| 3 | `DataBaseVersion` | varchar(20) | 否 |  | 数据库引擎版本 |
| 4 | `ToolsNetDataBaseVersion` | int | 否 |  | ToolsNet 数据库结构版本号 |
| 5 | `ReleaseVersion` | varchar(50) | 否 |  | 软件发布版本（如 ACDC 3.1） |
| 6 | `PlantName` | nvarchar(50) | 否 |  | 工厂名（多工厂部署时区分实例） |
| 7 | `BatchLevel` | int | 是 |  | 批次层级 |

#### `TNDC_Legacy.SystemInfoLog`　｜　20 行（精确）　｜　8 列

**作用**：兼容层标识变更历史，20 行。

**主键**：无（堆表）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `DataBaseID` | uniqueidentifier | 否 |  | 数据库实例 GUID |
| 2 | `DataBaseType` | varchar(10) | 否 |  | 数据库类型（MSSQL） |
| 3 | `DataBaseVersion` | varchar(20) | 否 |  | 数据库引擎版本 |
| 4 | `ToolsNetDataBaseVersion` | int | 否 |  | ToolsNet 数据库结构版本号 |
| 5 | `ReleaseVersion` | varchar(50) | 否 |  | 软件发布版本（如 ACDC 3.1） |
| 6 | `PlantName` | nvarchar(50) | 否 |  | 工厂名（多工厂部署时区分实例） |
| 7 | `BatchLevel` | int | 是 |  | 批次层级 |
| 8 | `TimeStamp` | datetime | 是 |  | 时间戳（并发控制/行版本） |

#### `TNDC_Legacy.RuleBase`　｜　0 行（精确）　｜　7 列　｜　**空表**

**作用**：兼容层规则配置。**0 行**。

**主键**：`ID`（bigint，自增）

**外键**：1 条 ｜ `RuleGroupID` → `TNDC_Legacy.RuleGroup.ID`

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK 自增 | 自增主键 |
| 2 | `RuleGroupID` | bigint | 否 |  | 规则组 → RuleGroup.ID |
| 3 | `RuleSubGroupCode` | nvarchar(50) | 否 |  | 规则子组编码 |
| 4 | `RuleTypeCode` | nvarchar(50) | 否 |  | 规则类型编码 |
| 5 | `RuleTypeValue` | nvarchar(50) | 是 |  | 规则类型取值 |
| 6 | `RuleCode` | nvarchar(50) | 是 |  | 规则编码 |
| 7 | `RuleValue` | nvarchar(50) | 是 |  | 规则取值 |

#### `TNDC_Legacy.RuleGroup`　｜　0 行（精确）　｜　3 列　｜　**空表**

**作用**：兼容层规则组。**0 行**。

**主键**：`ID`（bigint）

| # | 列名 | 类型 | 可空 | 键 | 说明 |
|---|---|---|---|---|---|
| 1 | `ID` | bigint | 否 | PK | 自增主键 |
| 2 | `ShortDescription` | nvarchar(100) | 是 |  | 简称（界面显示） |
| 3 | `LanguageConstant` | nvarchar(100) | 是 |  | 多语言资源键（界面显示用，不含正文） |


---

# 6 外键关系总表（281 条）

全部外键均为 `ON DELETE NO ACTION / ON UPDATE NO ACTION`，**没有任何级联删除**。删主表不会带走子表，做数据清理必须按依赖顺序手工删，否则留下孤儿行——现场 `Result` 2345 万行对应 `ResultTightening` 2346 万行、`ResultIdentification` 2346 万行，差值 7000–7500 行就是历史清理留下的痕迹。

| # | 子表.列 | 父表.列 | 约束名 |
|---|---|---|---|
| 1 | `ACDC.ControllerBase.SystemTypeId` | `ACDC.SystemType.ID` | FK_ControllerBase_SystemType |
| 2 | `ACDC.DeviceLocation.DeviceLocationInFactoryID` | `ACDC.DeviceLocationInFactory.ID` | FK_DeviceLocation_DeviceLocationInFactory |
| 3 | `ACDC.DeviceLocation.DeviceLocationInProductVariantID` | `ACDC.DeviceLocationInProductVariant.ID` | FK_DeviceLocation_DeviceLocationInProductVariant |
| 4 | `ACDC.ErrorInformation.PropertyType` | `ACDC.ErrorPropertyType.ID` | FK_ErrorInformation_PropertyType |
| 5 | `ACDC.ErrorInformation.SystemTypeID` | `ACDC.SystemType.ID` | FK_ErrorInformation_SystemType |
| 6 | `ACDC.Event.EventCodeID` | `ACDC.EventCode.ID` | FK_Event_EventCode |
| 7 | `ACDC.Event.UnitID` | `ACDC.Unit.ID` | FK_Event_Unit |
| 8 | `ACDC.EventCode.CategoryID` | `ACDC.EventCategory.ID` | FK_EventCode_EventCategory |
| 9 | `ACDC.EventCode.EventLevelID` | `ACDC.EventLevel.ID` | FK_EventCode_EventLevel |
| 10 | `ACDC.EventCode.EventTypeID` | `ACDC.EventType.ID` | FK_EventCode_EventType |
| 11 | `ACDC.EventCode.SystemTypeID` | `ACDC.SystemType.ID` | FK_EventCode_SystemType |
| 12 | `ACDC.EventExtraParameterType.ParameterGroupingID` | `ACDC.ParameterGrouping.ID` | FK_EvtExtraParType_ParGroup |
| 13 | `ACDC.EventExtraParameterType.SystemTypeID` | `ACDC.SystemType.ID` | FK_EvtExtraParType_SystemType |
| 14 | `ACDC.EventParameterFloat.EventID` | `ACDC.Event.ID` | FK_EventParameterFloat_Event |
| 15 | `ACDC.EventParameterInt.EventID` | `ACDC.Event.ID` | FK_EventParameterInt_Event |
| 16 | `ACDC.EventParameterString.EventID` | `ACDC.Event.ID` | FK_EventParameterString_Event |
| 17 | `ACDC.EventToEventExtraInformation.EventExtraInformationID` | `ACDC.EventExtraInformation.ID` | FK_EvtToEvtXinfo_EvtXinfo |
| 18 | `ACDC.EventToEventExtraInformation.EventID` | `ACDC.Event.ID` | FK_EvtToEvtXinfo_Event |
| 19 | `ACDC.EventToEventExtraInformation.ExtraInformationTypeID` | `ACDC.ExtraInformationType.ID` | FK_EvtToEvtXinfo_XinfoType |
| 20 | `ACDC.EventToEventType.EventID` | `ACDC.Event.ID` | FK_EventToEventType_Event |
| 21 | `ACDC.EventToEventType.EventTypeID` | `ACDC.EventType.ID` | FK_EventToEventType_EventType |
| 22 | `ACDC.EventToResult.EventID` | `ACDC.Event.ID` | FK_EventToResult_Event |
| 23 | `ACDC.EventToResult.ResultID` | `ACDC.Result.ID` | FK_EventToResult_Result |
| 24 | `ACDC.EventToTool.EventID` | `ACDC.Event.ID` | FK_EventToTool_Event |
| 25 | `ACDC.EventToTool.ToolID` | `ACDC.Tool.ID` | FK_EventToTool_Tool |
| 26 | `ACDC.EventToToolPart.EventID` | `ACDC.Event.ID` | FK_EventToToolPart_Event |
| 27 | `ACDC.EventToToolPart.ToolPartID` | `ACDC.ToolPart.ID` | FK_EventToToolPart_ToolPart |
| 28 | `ACDC.ExportLogDetail.ExportLogID` | `ACDC.ExportLog.ID` | FK_ExportLogDetail_ExportLog |
| 29 | `ACDC.ExtraParameterType.EntityTypeID` | `ACDC.EntityType.ID` | FK_ExtraParType_EntityType |
| 30 | `ACDC.ExtraParameterType.ParameterGroupingID` | `ACDC.ParameterGrouping.ID` | FK_ExtraParType_ParGroup |
| 31 | `ACDC.ExtraParameterType.ParameterSubGroupingID` | `ACDC.ParameterSubGrouping.ID` | FK_ParameterSubGrouping |
| 32 | `ACDC.ExtraParameterType.SystemTypeID` | `ACDC.SystemType.ID` | FK_ExtraParType_SystemType |
| 33 | `ACDC.ExtraParameterTypeLookup.ExtraParameterTypeID` | `ACDC.ExtraParameterType.ID` | FK_XPTypeLup_XPType |
| 34 | `ACDC.GraphBase.GraphTypeID` | `ACDC.GraphType.ID` | FK_GraphBase_GraphType |
| 35 | `ACDC.GraphExtraParameterType.ParameterGroupingID` | `ACDC.ParameterGrouping.ID` | FK_GphExtraParType_ParGroup |
| 36 | `ACDC.GraphExtraParameterType.SystemTypeID` | `ACDC.SystemType.ID` | FK_GphExtraParType_SystemType |
| 37 | `ACDC.GraphToGraphExtraInformation.ExtraInformationTypeID` | `ACDC.ExtraInformationType.ID` | FK_GphToGphXinfo_XinfoType |
| 38 | `ACDC.GraphToGraphExtraInformation.GraphExtraInformationID` | `ACDC.GraphExtraInformation.ID` | FK_GphToGphXinfo_GphXinfo |
| 39 | `ACDC.GraphToGraphExtraInformation.GraphID` | `ACDC.GraphBase.ID` | FK_GphToGphXinfo_GraphBase |
| 40 | `ACDC.HistoryData.HistoryCategoryID` | `ACDC.HistoryCategory.ID` | FK_HistoryData_HistoryCategoryID |
| 41 | `ACDC.HistoryData.HistoryDataTypeID` | `ACDC.HistoryDataType.ID` | FK_HistoryData_HistoryDatyaTypeID |
| 42 | `ACDC.HistoryData.HistoryID` | `ACDC.History.ID` | FK_HistoryData_HistoryID |
| 43 | `ACDC.JobResult.JobResultStatusTypeID` | `ACDC.JobResultStatusType.ID` | FK_JobResult_JobResultStatusType |
| 44 | `ACDC.JobResult.ProgramID` | `ACDC.Program.ID` | FK_JobResult_Program |
| 45 | `ACDC.JobResult.UnitID` | `ACDC.Unit.ID` | FK_JobResult_Unit |
| 46 | `ACDC.LatestResultPerProgram.OriginalProgramID` | `ACDC.Program.ID` | FK_LatestResultPerProgram_ProgramID |
| 47 | `ACDC.LatestResultPerProgram.ResultID` | `ACDC.Result.ID` | FK_LatestResultPerProgram_ResultID |
| 48 | `ACDC.LatestResultPerTool.DeviceLocationID` | `ACDC.DeviceLocation.ID` | FK_LatestResultPerTool_DeviceLocation |
| 49 | `ACDC.LatestResultPerTool.ResultID` | `ACDC.Result.ID` | FK_LatestResultPerTool_ResultID |
| 50 | `ACDC.LatestResultPerTool.ToolID` | `ACDC.Tool.ID` | FK_LatestResultPerTool_Tool |
| 51 | `ACDC.LatestResultPerUnit.ResultID` | `ACDC.Result.ID` | FK_LatestResultPerUnit_ResultID |
| 52 | `ACDC.LatestResultPerUnit.UnitID` | `ACDC.Unit.ID` | FK_LatestResultPerUnit_UnitID |
| 53 | `ACDC.MaintenanceResult.MaintenanceLogId` | `ACDC.MaintenanceLog.ID` | FK_MaintenanceResult_MaintenanceLog |
| 54 | `ACDC.MeasurementPoint.GraphID` | `ACDC.GraphBase.ID` | FK_MeasurementPoint_GraphBase |
| 55 | `ACDC.MergeLogDetail.MergeLogID` | `ACDC.MergeLog.ID` | FK_MergeLogD_MergeLog |
| 56 | `ACDC.MigrationLogDetail.MigrationLogID` | `ACDC.MigrationLog.ID` | FK_MigrationLogD_MigrationLog |
| 57 | `ACDC.PcBoltDetailNOKReason.BoltDetailResultID` | `ACDC.PcBoltDetailResult.ID` | FK_PcBoltDetailNOKReason_BoltDetailResultID |
| 58 | `ACDC.PcBoltDetailNOKReason.NOKReasonID` | `ACDC.PcNOKReason.ID` | FK_PcBoltDetailNOKReason_NOKReasonID |
| 59 | `ACDC.PcBoltDetailResult.LocationID` | `ACDC.PcLocation.ID` | FK_PcBoltDetailResult_LocationID |
| 60 | `ACDC.PcBoltDetailResult.OperatorID` | `ACDC.PcOperator.ID` | FK_PcBoltDetailResult_OperatorID |
| 61 | `ACDC.PcBoltDetailResult.ResultStatusTypeID` | `ACDC.ResultStatusType.ID` | FK_PcBoltDetailResult_ResultStatusTypeID |
| 62 | `ACDC.PcBoltDetailResult.TighteningResultID` | `ACDC.PcTighteningResult.ID` | FK_PcBoltDetailResult_TighteningResultID |
| 63 | `ACDC.PcBoltDetailResult.ToolID` | `ACDC.PcDevice.ID` | FK_PcBoltDetailResult_DeviceID |
| 64 | `ACDC.PcBoltDetailResultValueLegacy.BoltDetailResultID` | `ACDC.PcBoltDetailResult.ID` | FK_PcBoltDetailResultValueLegacy_BoltDetailResultID |
| 65 | `ACDC.PcDevice.ParentID` | `ACDC.PcDevice.ID` | FK_PcDevice_ParentID |
| 66 | `ACDC.PcLocation.ParentID` | `ACDC.PcLocation.ID` | FK_Location_ParentLocation |
| 67 | `ACDC.PcOtherAssemblyNOKReason.NOKReasonID` | `ACDC.PcNOKReason.ID` | FK_PcOtherAssemblyNOKReason_NOKReasonID |
| 68 | `ACDC.PcOtherAssemblyNOKReason.OtherAssemblyResultID` | `ACDC.PcOtherAssemblyResult.ID` | FK_PcOtherAssemblyNOKReason_OtherAssemblyResultID |
| 69 | `ACDC.PcOtherAssemblyResult.DeviceID` | `ACDC.PcDevice.ID` | FK_PcOtherAssemblyResult_DeviceID |
| 70 | `ACDC.PcOtherAssemblyResult.LocationID` | `ACDC.PcLocation.ID` | FK_PcOtherAssemblyResult_LocationID |
| 71 | `ACDC.PcOtherAssemblyResult.OperatorID` | `ACDC.PcOperator.ID` | FK_PcOtherAssemblyResult_OperatorID |
| 72 | `ACDC.PcOtherAssemblyResult.ResultDataID` | `ACDC.PcResultData.ID` | FK_PcOtherAssemblyResult_ResultDataID |
| 73 | `ACDC.PcOtherAssemblyResult.ResultStatusTypeID` | `ACDC.ResultStatusType.ID` | FK_PcOtherAssemblyResult_ResultStatusTypeID |
| 74 | `ACDC.PcPRCode.PRFamilyID` | `ACDC.PcPRFamily.ID` | FK_PcPRCode_PRFamilyID |
| 75 | `ACDC.PcProduct.ResultStatusTypeID` | `ACDC.ResultStatusType.ID` | FK_PcProduct_ResultStatusTypeID |
| 76 | `ACDC.PcProductNOKReason.NOKReasonID` | `ACDC.PcNOKReason.ID` | FK_PcProductNOKReason_NOKReasonID |
| 77 | `ACDC.PcProductNOKReason.ProductID` | `ACDC.PcProduct.ID` | FK_PcProductNOKReason_ProductID |
| 78 | `ACDC.PcProductNOKReason.ResultDataID` | `ACDC.PcResultData.ID` | FK_PcProductNOKReason_ResultDataID |
| 79 | `ACDC.PcProductToPRCode.PRCodeID` | `ACDC.PcPRCode.ID` | FK_PcProductToPRCode_PRCodeID |
| 80 | `ACDC.PcProductToPRCode.ProductID` | `ACDC.PcProduct.ID` | FK_PcProductToPRCode_ProductID |
| 81 | `ACDC.PcResultData.OriginLocationID` | `ACDC.PcLocation.ID` | FK_PcResultData_OriginLocationID |
| 82 | `ACDC.PcResultData.ProductID` | `ACDC.PcProduct.ID` | FK_PcResultData_ProductID |
| 83 | `ACDC.PcTighteningResult.LocationID` | `ACDC.PcLocation.ID` | FK_PcTighteningResult_LocationID |
| 84 | `ACDC.PcTighteningResult.OperatorID` | `ACDC.PcOperator.ID` | FK_PcTighteningResult_OperatorID |
| 85 | `ACDC.PcTighteningResult.ResultDataID` | `ACDC.PcResultData.ID` | FK_PcTighteningResult_ResultDataID |
| 86 | `ACDC.PcTighteningResult.ResultStatusTypeID` | `ACDC.ResultStatusType.ID` | FK_PcTighteningResult_ResultStatusTypeID |
| 87 | `ACDC.Program.OriginalProgramVersionID` | `ACDC.Program.ID` | FK_Program_OriginalProgram |
| 88 | `ACDC.Program.ProgramTypeID` | `ACDC.ProgramType.ID` | FK_Program_ProgramType |
| 89 | `ACDC.ProgramApproval.ProgramID` | `ACDC.Program.ID` | FK_ProgramApproval_Program |
| 90 | `ACDC.ProgramApproval.UnitID` | `ACDC.Unit.ID` | FK_ProgramApproval_Unit |
| 91 | `ACDC.ProgramData.ProgramID` | `ACDC.Program.ID` | FK_ProgramData_Program |
| 92 | `ACDC.ProgramExtraParamTypeLookup.ProgramExtraParameterTypeID` | `ACDC.ProgramExtraParameterType.ID` | FK_PgmXPTypeLup_PgmXPType |
| 93 | `ACDC.ProgramExtraParameterType.ParameterGroupingID` | `ACDC.ParameterGrouping.ID` | FK_PrgExtraParType_ParGroup |
| 94 | `ACDC.ProgramExtraParameterType.SystemTypeID` | `ACDC.SystemType.ID` | FK_PrgExtraParType_SystemType |
| 95 | `ACDC.ProgramParameter.ProgramID` | `ACDC.Program.ID` | FK_ProgramParameter_Program |
| 96 | `ACDC.ProgramParameter.ProgramParameterTypeID` | `ACDC.ProgramParameterType.ID` | FK_ProgramParameter_ProgramParameterType |
| 97 | `ACDC.ProgramParameter.ProgramParameterUnitTypeID` | `ACDC.ProgramParameterUnitType.ID` | FK_ProgramParameter_ProgramParameterUnitType |
| 98 | `ACDC.ProgramToMasterProgram.MasterProgramID` | `ACDC.Program.ID` | FK_ProgramToMasterProgram_Program_Parent |
| 99 | `ACDC.ProgramToMasterProgram.ProgramID` | `ACDC.Program.ID` | FK_ProgramToMasterProgram_Program |
| 100 | `ACDC.ReferenceGraph.ProgramID` | `ACDC.Program.ID` | FK_ReferenceGraph_Program |
| 101 | `ACDC.ReferenceGraph.ResultID` | `ACDC.Result.ID` | FK_ReferenceGraph_Result |
| 102 | `ACDC.ReportStructurePath.PathGroupID` | `ACDC.ReportStructurePathGroup.ID` | FK_ReportStructurePath_ReportStructurePathGroup |
| 103 | `ACDC.ReportStructurePathGroupToAD.ReportStructurePathGroupID` | `ACDC.ReportStructurePathGroup.ID` | FK_RStrPathGrpToAD_RStrPathGrp |
| 104 | `ACDC.ReportStructurePathToUnit.PathID` | `ACDC.ReportStructurePath.ID` | FK_ReportStructurePathToUnit_RepStrPath |
| 105 | `ACDC.ReportStructurePathToUnit.UnitID` | `ACDC.Unit.ID` | FK_ReportStructurePathToUnit_Unit |
| 106 | `ACDC.Result.BatchManipulationTypeID` | `ACDC.BatchManipulationType.ID` | FK_Result_BatchManipulationType |
| 107 | `ACDC.Result.PositionID` | `ACDC.Position.ID` | FK_Result_Position |
| 108 | `ACDC.Result.ProgramID` | `ACDC.Program.ID` | FK_Result_Program |
| 109 | `ACDC.Result.ResultStatusTypeID` | `ACDC.ResultStatusType.ID` | FK_Result_ResultStatusType |
| 110 | `ACDC.Result.UnifiedResultStatusTypeID` | `ACDC.UnifiedResultStatusType.ID` | FK_Result_UnifiedResultStatusType |
| 111 | `ACDC.Result.UnitID` | `ACDC.Unit.ID` | FK_Result_Unit |
| 112 | `ACDC.ResultExtraParamTypeLookup.ResultExtraParameterTypeID` | `ACDC.ResultExtraParameterType.ID` | FK_ResXPTypeLup_ResXPType |
| 113 | `ACDC.ResultExtraParameterType.ParameterGroupingID` | `ACDC.ParameterGrouping.ID` | FK_ResExtraParType_ParGroup |
| 114 | `ACDC.ResultExtraParameterType.SystemTypeID` | `ACDC.SystemType.ID` | FK_ResExtraParType_SystemType |
| 115 | `ACDC.ResultFluid.FluidFillLevelStatusID` | `ACDC.ResultStatusType.ID` | FK_ResFluid_FFLStatus |
| 116 | `ACDC.ResultFluid.ResultID` | `ACDC.Result.ID` | FK_ResFluid_Result |
| 117 | `ACDC.ResultFluid.ResultStatusTypeID` | `ACDC.ResultStatusType.ID` | FK_ResultFluid_ResultStatusType |
| 118 | `ACDC.ResultFluid.VacuumCheckLevelStatusID` | `ACDC.ResultStatusType.ID` | FK_ResFluid_VCLStatus |
| 119 | `ACDC.ResultIdentifier.ResultIdentifierTypeID` | `ACDC.ResultIdentifierType.ID` | FK_ResultIdentifier_ResIdType |
| 120 | `ACDC.ResultOtherData.ResultID` | `ACDC.Result.ID` | FK_ResOD_Result |
| 121 | `ACDC.ResultPress.ResultID` | `ACDC.Result.ID` | FK_ResultPress_Result |
| 122 | `ACDC.ResultStep.ResultID` | `ACDC.Result.ID` | FK_ResultStep_Result |
| 123 | `ACDC.ResultStep.ResultStepID` | `ACDC.ResultStep.ID` | FK_ResultStep_ResultStep |
| 124 | `ACDC.ResultStepValueFloat.ResultStepID` | `ACDC.ResultStep.ID` | FK_ResultStepValueFloat_ResultStep |
| 125 | `ACDC.ResultStepValueFloat.ResultStepValueTypeID` | `ACDC.ResultStepValueType.ID` | FK_ResultStepValueFloat_ResultStepValueType |
| 126 | `ACDC.ResultStepValueInteger.ResultStepID` | `ACDC.ResultStep.ID` | FK_ResultStepValueInteger_ResultStep |
| 127 | `ACDC.ResultStepValueInteger.ResultStepValueTypeID` | `ACDC.ResultStepValueIntegerLookup.ResultStepValueTypeID` | FK_ResultStepValueInteger_ResultStepValueIntegerLookup |
| 128 | `ACDC.ResultStepValueInteger.ResultStepValueTypeID` | `ACDC.ResultStepValueType.ID` | FK_ResultStepValueInteger_ResultStepValueType |
| 129 | `ACDC.ResultStepValueInteger.StepItemValue` | `ACDC.ResultStepValueIntegerLookup.ResultStepItemValue` | FK_ResultStepValueInteger_ResultStepValueIntegerLookup |
| 130 | `ACDC.ResultStepValueIntegerLookup.ResultStepValueTypeID` | `ACDC.ResultStepValueType.ID` | FK_ResultStepValueIntegerLookup_ResultStepValueType |
| 131 | `ACDC.ResultStepValueString.ResultStepID` | `ACDC.ResultStep.ID` | FK_ResultStepValueString_ResultStep |
| 132 | `ACDC.ResultStepValueString.ResultStepValueTypeID` | `ACDC.ResultStepValueType.ID` | FK_ResultStepValueString_ResultStepValueType |
| 133 | `ACDC.ResultStepValueType.SystemTypeID` | `ACDC.SystemType.ID` | FK_ResultStepValueType_SystemType |
| 134 | `ACDC.ResultTightening.FinalAngleStatusID` | `ACDC.ResultStatusType.ID` | FK_ResultTightening_ResultStatusType |
| 135 | `ACDC.ResultTightening.FinalTorqueStatusID` | `ACDC.ResultStatusType.ID` | FK_ResultTightening_ResultStatusType1 |
| 136 | `ACDC.ResultTightening.ResultID` | `ACDC.Result.ID` | FK_ResultTightening_Result |
| 137 | `ACDC.ResultTightening.RundownAngleStatusID` | `ACDC.ResultStatusType.ID` | FK_ResultTightening_ResultStatusType2 |
| 138 | `ACDC.ResultToDeviceLocation.DeviceLocationID` | `ACDC.DeviceLocation.ID` | FK_ResultToDeviceLocation_DeviceLocation |
| 139 | `ACDC.ResultToDeviceLocation.ResultID` | `ACDC.Result.ID` | FK_ResultToDeviceLocation_Result |
| 140 | `ACDC.ResultToErrorInformation.ErrorInformationID` | `ACDC.ErrorInformation.ID` | FK_ResultToErrorInformation_ErrorInformation |
| 141 | `ACDC.ResultToErrorInformation.ResultID` | `ACDC.Result.ID` | FK_ResultToErrorInformation_Result |
| 142 | `ACDC.ResultToGraph.GraphID` | `ACDC.GraphBase.ID` | FK_ResultToGraph_GraphBase |
| 143 | `ACDC.ResultToGraph.ResultID` | `ACDC.Result.ID` | FK_ResultToGraph_Result |
| 144 | `ACDC.ResultToHistory.HistoryID` | `ACDC.History.ID` | FK_ResultToHistory_HistoryID |
| 145 | `ACDC.ResultToHistory.ResultID` | `ACDC.Result.ID` | FK_ResultToHistory_ResultID |
| 146 | `ACDC.ResultToJobResult.JobResultID` | `ACDC.JobResult.ID` | FK_ResToJobRes_JobResult |
| 147 | `ACDC.ResultToJobResult.ResultID` | `ACDC.Result.ID` | FK_ResToJobRes_Result |
| 148 | `ACDC.ResultToReferenceResult.OriginalResultID` | `ACDC.Result.ID` | FK_ResToRefRes_OrgRes |
| 149 | `ACDC.ResultToReferenceResult.ReferenceResultID` | `ACDC.Result.ID` | FK_ResToRefRes_RefRes |
| 150 | `ACDC.ResultToResultExtraInformation.ExtraInformationTypeID` | `ACDC.ExtraInformationType.ID` | FK_ResToResXinfo_XinfoType |
| 151 | `ACDC.ResultToResultExtraInformation.ResultExtraInformationID` | `ACDC.ResultExtraInformation.ID` | FK_ResToResXinfo_ResXinfo |
| 152 | `ACDC.ResultToResultExtraInformation.ResultID` | `ACDC.Result.ID` | FK_ResToResXinfo_Result |
| 153 | `ACDC.ResultToResultIdentifier.ResultID` | `ACDC.Result.ID` | FK_ResultToResultIdentifier_Result |
| 154 | `ACDC.ResultToResultIdentifier.ResultIdentifierID` | `ACDC.ResultIdentifier.ID` | FK_ResultToResultIdentifier_ResultIdentifier |
| 155 | `ACDC.ResultToShift.ResultID` | `ACDC.Result.ID` | FK_ResultToShift_Result |
| 156 | `ACDC.ResultToShift.ShiftID` | `ACDC.Shift.ID` | FK_ResultToShift_Shift |
| 157 | `ACDC.ResultToTool.ResultID` | `ACDC.Result.ID` | FK_ResultToTool_Result |
| 158 | `ACDC.ResultToTool.ToolID` | `ACDC.Tool.ID` | FK_ResultToTool_Tool |
| 159 | `ACDC.ResultValueFloat.ResultID` | `ACDC.Result.ID` | FK_ResultValueFloat_Result |
| 160 | `ACDC.ResultValueFloat.ResultValueTypeID` | `ACDC.ResultValueType.ID` | FK_ResultValueFloat_ResultValueType |
| 161 | `ACDC.ResultValueInteger.ItemValue` | `ACDC.ResultValueIntegerLookup.ResultItemValue` | FK_ResultValueInteger_ResultValueIntegerLookup |
| 162 | `ACDC.ResultValueInteger.ResultID` | `ACDC.Result.ID` | FK_ResultValueInteger_Result |
| 163 | `ACDC.ResultValueInteger.ResultValueTypeID` | `ACDC.ResultValueIntegerLookup.ResultValueTypeID` | FK_ResultValueInteger_ResultValueIntegerLookup |
| 164 | `ACDC.ResultValueInteger.ResultValueTypeID` | `ACDC.ResultValueType.ID` | FK_ResultValueInteger_ResultValueType |
| 165 | `ACDC.ResultValueIntegerLookup.ResultValueTypeID` | `ACDC.ResultValueType.ID` | FK_ResultValueIntegerLookup_ResultValueType |
| 166 | `ACDC.ResultValueSortOrder.ResultValueTypeID` | `ACDC.ResultValueType.ID` | FK_ResultValueSortOrder_ResultValueType |
| 167 | `ACDC.ResultValueString.ResultID` | `ACDC.Result.ID` | FK_ResultValueString_Result |
| 168 | `ACDC.ResultValueString.ResultValueTypeID` | `ACDC.ResultValueType.ID` | FK_ResultValueString_ResultValueType |
| 169 | `ACDC.ResultValueType.SystemTypeID` | `ACDC.SystemType.ID` | FK_ResultValueType_SystemType |
| 170 | `ACDC.RuleBase.RuleGroupID` | `ACDC.RuleGroup.ID` | FK_RuleBase_RuleGroup |
| 171 | `ACDC.SPCAlarms.PositionID` | `ACDC.Position.ID` | FK_SPCAlarms_Position |
| 172 | `ACDC.SPCAlarms.ProgramID` | `ACDC.Program.ID` | FK_SPCAlarms_Program |
| 173 | `ACDC.SPCAlarms.UnitID` | `ACDC.Unit.ID` | FK_SPCAlarms_Unit |
| 174 | `ACDC.SPCLimits.ProgramID` | `ACDC.Program.ID` | FK_SPCLimits_Program |
| 175 | `ACDC.ShiftGroupStructure.ChildShiftGroupID` | `ACDC.ShiftGroup.ID` | FK_ShiftGroupStructure_Child |
| 176 | `ACDC.ShiftGroupStructure.ParentShiftGroupID` | `ACDC.ShiftGroup.ID` | FK_ShiftGroupStructure_Parent |
| 177 | `ACDC.ShiftToShiftGroup.ShiftGroupID` | `ACDC.ShiftGroup.ID` | FK_ShiftToShiftGrp_ShiftGrp |
| 178 | `ACDC.ShiftToShiftGroup.ShiftID` | `ACDC.Shift.ID` | FK_ShiftToShiftGrp_Shift |
| 179 | `ACDC.SystemTypeToReportStructurePath.ReportStructurePathID` | `ACDC.ReportStructurePath.ID` | FK_SystemTypeToReportStructurePath_ReportStructurePath |
| 180 | `ACDC.SystemTypeToReportStructurePath.SystemTypeID` | `ACDC.SystemType.ID` | FK_SystemTypeToReportStructurePath_SystemType |
| 181 | `ACDC.Tool.ToolTypeID` | `ACDC.ToolType.ID` | FK_Tool_ToolType |
| 182 | `ACDC.ToolData.ToolID` | `ACDC.Tool.ID` | FK_ToolData_Tool |
| 183 | `ACDC.ToolExtraParameterType.ParameterGroupingID` | `ACDC.ParameterGrouping.ID` | FK_ToolExtraParType_ParGroup |
| 184 | `ACDC.ToolExtraParameterType.SystemTypeID` | `ACDC.SystemType.ID` | FK_ToolExtraParType_SystemType |
| 185 | `ACDC.ToolPart.ToolPartTypeID` | `ACDC.ToolPartType.ID` | FK_ToolPart_ToolPartType |
| 186 | `ACDC.ToolPartToHistory.HistoryID` | `ACDC.History.ID` | FK_ToolPartToHistory_HistoryID |
| 187 | `ACDC.ToolPartToHistory.ToolPartID` | `ACDC.ToolPart.ID` | FK_ToolPartToHistory_ToolPartID |
| 188 | `ACDC.ToolToHistory.HistoryID` | `ACDC.History.ID` | FK_ToolToHistory_HistoryID |
| 189 | `ACDC.ToolToHistory.ToolID` | `ACDC.Tool.ID` | FK_ToolToHistory_ToolID |
| 190 | `ACDC.ToolToToolMaintenance.ToolID` | `ACDC.Tool.ID` | FK_ToolToToolMaintenance_Tool |
| 191 | `ACDC.ToolToToolMaintenance.ToolMaintenanceID` | `ACDC.ToolMaintenance.ID` | FK_ToolToToolMaintenance_ToolMaintenanceID |
| 192 | `ACDC.ToolToToolPart.ToolID` | `ACDC.Tool.ID` | FK_ToolToToolPart_ToolID |
| 193 | `ACDC.ToolToToolPart.ToolPartID` | `ACDC.ToolPart.ID` | FK_ToolToToolPart_ToolPartID |
| 194 | `ACDC.ToolToUnit.PositionID` | `ACDC.Position.ID` | FK_ToolToUnit_Position |
| 195 | `ACDC.ToolToUnit.ResultID` | `ACDC.Result.ID` | FK_ToolToUnit_Result |
| 196 | `ACDC.ToolToUnit.ToolID` | `ACDC.Tool.ID` | FK_ToolToUnit_Tool |
| 197 | `ACDC.ToolToUnit.UnitID` | `ACDC.Unit.ID` | FK_ToolToUnit_Unit |
| 198 | `ACDC.UnBoundReferenceResult.OriginalResultID` | `ACDC.Result.ID` | FK_UnBoundRefRes_OrgRes |
| 199 | `ACDC.Unit.MasterUnitID` | `ACDC.Unit.ID` | FK_Unit_MasterUnit |
| 200 | `ACDC.Unit.OriginalUnitVersionID` | `ACDC.Unit.ID` | FK_Unit_OriginalUnit |
| 201 | `ACDC.Unit.SystemTypeID` | `ACDC.SystemType.ID` | FK_Unit_SystemType |
| 202 | `ACDC.UnitLink.UnitID` | `ACDC.Unit.ID` | FK_UnitLink_Unit |
| 203 | `ACDC.UnitLink.UnitIDForNaming` | `ACDC.Unit.ID` | FK_UnitLink_UnitForNaming |
| 204 | `ACDC.UnitPart.UnitPartTypeID` | `ACDC.UnitPartType.ID` | FK_UnitPart_UnitPartType |
| 205 | `ACDC.UnitReporting.UnitID` | `ACDC.Unit.ID` | FK_UnitReporting_Unit |
| 206 | `ACDC.UnitToHistory.HistoryID` | `ACDC.History.ID` | FK_UnitToHistory_HistoryID |
| 207 | `ACDC.UnitToHistory.UnitID` | `ACDC.Unit.ID` | FK_UnitToHistory_UnitID |
| 208 | `ACDC.UnitToMasterUnit.MasterUnitID` | `ACDC.Unit.ID` | FK_UnitToMasterUnit_MasterUnitID |
| 209 | `ACDC.UnitToMasterUnit.UnitID` | `ACDC.Unit.ID` | FK_UnitToMasterUnit_UnitID |
| 210 | `ACDC.UnitToProgram.ProgramID` | `ACDC.Program.ID` | FK_UnitToProgram_Program |
| 211 | `ACDC.UnitToProgram.UnitID` | `ACDC.Unit.ID` | FK_UnitToProgram_Unit |
| 212 | `ACDC.UnitToUnitExtraInformation.ExtraInformationTypeID` | `ACDC.ExtraInformationType.ID` | FK_UntToUntXInfo_ExtraInfoType |
| 213 | `ACDC.UnitToUnitExtraInformation.UnitExtraInformationID` | `ACDC.UnitExtraInformation.ID` | FK_UntToUntXInfo_UntXtrInfo |
| 214 | `ACDC.UnitToUnitExtraInformation.UnitID` | `ACDC.Unit.ID` | FK_UntToUntXInfo_Unit |
| 215 | `ACDC.UnitToUnitPart.UnitID` | `ACDC.Unit.ID` | FK_UnitToUnitPart_UnitID |
| 216 | `ACDC.UnitToUnitPart.UnitPartID` | `ACDC.UnitPart.ID` | FK_UnitToUnitPart_UnitPartID |
| 217 | `TNDC_Legacy.MaintenanceResult.MaintenanceLogId` | `TNDC_Legacy.MaintenanceLog.ID` | FK_MaintenanceResult_MaintenanceLog |
| 218 | `TNDC_Legacy.OpenProtocolEventConstraint.OpenProtocolUnitKeysID` | `TNDC_Legacy.OpenProtocolUnitKeys.ID` | FK_OpenProtocolEventKeys_OpenProtocolKeys |
| 219 | `TNDC_Legacy.OpenProtocolProgramKeys.OpenProtocolUnitKeysID` | `TNDC_Legacy.OpenProtocolUnitKeys.ID` | FK_OpenProtocolProgramKeys_OpenProtocolUnitKeys |
| 220 | `TNDC_Legacy.OpenProtocolResultConstraint.OpenProtocolProgramKeysID` | `TNDC_Legacy.OpenProtocolProgramKeys.ID` | FK_OpenProtocolResultConstraint_OpenProtocolProgramKeys |
| 221 | `TNDC_Legacy.PF6000EventConstraint.PF6000UnitKeysID` | `TNDC_Legacy.PF6000UnitKeys.ID` | FK_PF6000EventConstraint_PF6000UnitKeys |
| 222 | `TNDC_Legacy.PF6000ProgramKeys.PF6000UnitKeysID` | `TNDC_Legacy.PF6000UnitKeys.ID` | FK_PF6000ProgramKeys_PF6000UnitKeys |
| 223 | `TNDC_Legacy.PF6000ResultConstraint.PF6000ProgramKeysID` | `TNDC_Legacy.PF6000ProgramKeys.ID` | FK_PF6000ResultConstraint_PF6000ProgramKeys |
| 224 | `TNDC_Legacy.PowerFocusEventConstraint.PowerFocusUnitKeysID` | `TNDC_Legacy.PowerFocusUnitKeys.ID` | FK_PowerFocusEventKeys_PowerFocusUnitKeys |
| 225 | `TNDC_Legacy.PowerFocusProgramKeys.PowerFocusUnitKeysID` | `TNDC_Legacy.PowerFocusUnitKeys.ID` | FK_PowerFocusProgramKeys_PowerFocusUnitKeys |
| 226 | `TNDC_Legacy.PowerFocusProgramParameter.PowerFocusParameterTypeID` | `TNDC_Legacy.PowerFocusProgramEnumLookup.PowerFocusProgramParameterTypeID` | FK_PowerFocusProgramParameter_PowerFocusProgramEnumLookup |
| 227 | `TNDC_Legacy.PowerFocusProgramParameter.PowerFocusParameterTypeID` | `TNDC_Legacy.PowerFocusProgramParameterType.ID` | FK_PowerFocusProgramParameter_PowerFocusProgramParameterType |
| 228 | `TNDC_Legacy.PowerFocusProgramParameter.ProgramID` | `TNDC_Legacy.PowerFocusProgramVersion.ProgramID` | FK_PowerFocusProgramParameter_PowerFocusProgramVersion |
| 229 | `TNDC_Legacy.PowerFocusProgramParameter.ValueInteger` | `TNDC_Legacy.PowerFocusProgramEnumLookup.ItemValue` | FK_PowerFocusProgramParameter_PowerFocusProgramEnumLookup |
| 230 | `TNDC_Legacy.PowerFocusResultConstraint.PowerFocusProgramKeysID` | `TNDC_Legacy.PowerFocusProgramKeys.ID` | FK_PowerFocusResultConstraint_PowerFocusProgramKeys |
| 231 | `TNDC_Legacy.PowerMacsEventConstraint.PowerMacsKeysID` | `TNDC_Legacy.PowerMacsUnitKeys.ID` | FK_PowerMacsEventConstraint_PowerMacsUnitKeys |
| 232 | `TNDC_Legacy.PowerMacsProgramKeys.PowerMacsUnitKeysID` | `TNDC_Legacy.PowerMacsUnitKeys.ID` | FK_PowerMacsProgramKeys_PowerMacsUnitKeys |
| 233 | `TNDC_Legacy.PowerMacsResultConstraint.PowerMacsProgramKeysID` | `TNDC_Legacy.PowerMacsProgramKeys.ID` | FK_PowerMacsResultConstraint_PowerMacsProgramKeys |
| 234 | `TNDC_Legacy.RuleBase.RuleGroupID` | `TNDC_Legacy.RuleGroup.ID` | FK_RuleBase_RuleGroup |
| 235 | `ToolsNet.ApplicationSettings.ApplicationID` | `ToolsNet.ApplicationBase.ID` | FK_AppSettings_AppBase |
| 236 | `ToolsNet.BoxAnalysisNotifyingSource.BoxAnalysisNotifyingID` | `ToolsNet.BoxAnalysisNotifying.ID` | FK_BoxAnaNtfSrc_BoxAnaNtf |
| 237 | `ToolsNet.BoxAnalysisNotifyingSource.UserContextID` | `ToolsNet.UserContext.ID` | FK_BoxAnaNtfSrc_UserContext |
| 238 | `ToolsNet.BoxAnalysisNotifyingTarget.BoxAnalysisNotifyingID` | `ToolsNet.BoxAnalysisNotifying.ID` | FK_BoxAnaNtfTrg_BoxAnaNtf |
| 239 | `ToolsNet.BoxAnalysisNotifyingTarget.NotifyingTargetID` | `ToolsNet.NotifyingTarget.ID` | FK_BoxAnaNtfTrg_NtfTrg |
| 240 | `ToolsNet.DocumentData.DocumentBaseID` | `ToolsNet.DocumentBase.ID` | FK_DocumentData_DocumentBase |
| 241 | `ToolsNet.EntityComment.CreatedBy` | `ToolsNet.UserBase.ID` | FK_EntityComment_UserBase |
| 242 | `ToolsNet.EventNotifyingSource.EventNotifyingID` | `ToolsNet.EventNotifying.ID` | FK_EventNotifSrc_EventNotif |
| 243 | `ToolsNet.EventNotifyingTarget.EventNotifyingID` | `ToolsNet.EventNotifying.ID` | FK_EventNotifTrg_EventNotif |
| 244 | `ToolsNet.EventNotifyingTarget.NotifyingTargetID` | `ToolsNet.NotifyingTarget.ID` | FK_EventNotifTrg_NotifTrg |
| 245 | `ToolsNet.FeatureToAD.FeatureID` | `ToolsNet.Feature.ID` | FK_FeatureToAD_Feature |
| 246 | `ToolsNet.GlobalUserContext.UserContextID` | `ToolsNet.UserContext.ID` | FK_GlobalUserContx_UserContx |
| 247 | `ToolsNet.MaintenanceResult.MaintenanceLogId` | `ToolsNet.MaintenanceLog.ID` | FK_MaintenanceResult_MaintenanceLog |
| 248 | `ToolsNet.MigrationLogDetail.MigrationLogID` | `ToolsNet.MigrationLog.ID` | FK_MigrationLogD_MigrationLog |
| 249 | `ToolsNet.NokTrendNotifyingSource.NokTrendNotifyingID` | `ToolsNet.NokTrendNotifying.ID` | FK_NokTrendNtfSrc_NokTrendNtf |
| 250 | `ToolsNet.NokTrendNotifyingTarget.NokTrendNotifyingID` | `ToolsNet.NokTrendNotifying.ID` | FK_NokTrendNtfTrg_NokTrendNtf |
| 251 | `ToolsNet.NokTrendNotifyingTarget.NotifyingTargetID` | `ToolsNet.NotifyingTarget.ID` | FK_NokTrendNtfTrg_NtfTrg |
| 252 | `ToolsNet.NonRptUnitNotifyingPlan.NonRptUnitNotifyingID` | `ToolsNet.NonRptUnitNotifying.ID` | FK_NonRptUNtfPln_NonRptUNtf |
| 253 | `ToolsNet.NonRptUnitNotifyingTarget.NonRptUnitNotifyingID` | `ToolsNet.NonRptUnitNotifying.ID` | FK_NonRptUNtfTgt_NonRptUNtf |
| 254 | `ToolsNet.NonRptUnitNotifyingTarget.NotifyingTargetID` | `ToolsNet.NotifyingTarget.ID` | FK_NonRptUNtfTgt_NtfTgt |
| 255 | `ToolsNet.ProgramChangeNotifyingSource.ProgramChangeNotifyingID` | `ToolsNet.ProgramChangeNotifying.ID` | FK_PgmChgNtfSrc_PgmChgNtf |
| 256 | `ToolsNet.ProgramChangeNotifyingTarget.NotifyingTargetID` | `ToolsNet.NotifyingTarget.ID` | FK_PgmChgNtfTrg_NtfTrg |
| 257 | `ToolsNet.ProgramChangeNotifyingTarget.ProgramChangeNotifyingID` | `ToolsNet.ProgramChangeNotifying.ID` | FK_PgmChgNtfTrg_PgmChgNtf |
| 258 | `ToolsNet.PushMessageData.PushMessageID` | `ToolsNet.PushMessage.ID` | FK_PushMsgData_PushMessage |
| 259 | `ToolsNet.PushMessageToUser.PushMessageID` | `ToolsNet.PushMessage.ID` | FK_PushMsgUser_PushMessage |
| 260 | `ToolsNet.PushMessageToUser.UserID` | `ToolsNet.UserBase.ID` | FK_PushMsgUser_UserBase |
| 261 | `ToolsNet.RuleBase.RuleGroupID` | `ToolsNet.RuleGroup.ID` | FK_RuleBase_RuleGroup |
| 262 | `ToolsNet.ScheduledReportNotifyingPlan.ScheduledReportNotifyingID` | `ToolsNet.ScheduledReportNotifying.ID` | FK_SchRptNtfPln_SchRptNtf |
| 263 | `ToolsNet.ScheduledReportNotifyingSource.ScheduledReportNotifyingID` | `ToolsNet.ScheduledReportNotifying.ID` | FK_SchRptNtfSrc_SchRptNtf |
| 264 | `ToolsNet.ScheduledReportNotifyingSource.UserContextID` | `ToolsNet.UserContext.ID` | FK_SchRptNtfSrc_UserContext |
| 265 | `ToolsNet.ScheduledReportNotifyingTarget.NotifyingTargetID` | `ToolsNet.NotifyingTarget.ID` | FK_SchRptNtfTgt_NtfTgt |
| 266 | `ToolsNet.ScheduledReportNotifyingTarget.ScheduledReportNotifyingID` | `ToolsNet.ScheduledReportNotifying.ID` | FK_SchRptNtfTgt_SchRptNtf |
| 267 | `ToolsNet.ServiceLogToDocument.DocumentBaseID` | `ToolsNet.DocumentBase.ID` | FK_SrvLogToDoc_Document |
| 268 | `ToolsNet.ServiceLogToDocument.ServiceLogID` | `ToolsNet.ServiceLog.ID` | FK_SrvLogToDoc_ServiceLog |
| 269 | `ToolsNet.StatusAlarmNotifyingSource.StatusAlarmNotifyingID` | `ToolsNet.StatusAlarmNotifying.ID` | FK_StAlarmNtfSrc_StAlarmNtf |
| 270 | `ToolsNet.StatusAlarmNotifyingSource.StatusAlarmNotifyingSpcLimitID` | `ToolsNet.StatusAlarmNotifyingSpcLimit.ID` | FK_StatusAlarmNotifyingSource_StatusAlarmNotifyingSpcLimit |
| 271 | `ToolsNet.StatusAlarmNotifyingTarget.NotifyingTargetID` | `ToolsNet.NotifyingTarget.ID` | FK_StAlarmNtfTrg_NtfTrg |
| 272 | `ToolsNet.StatusAlarmNotifyingTarget.StatusAlarmNotifyingID` | `ToolsNet.StatusAlarmNotifying.ID` | FK_StAlarmNtfTrg_StAlarmNtf |
| 273 | `ToolsNet.SumSchedReportNotifyingPlan.SumSchedReportNotifyingID` | `ToolsNet.SumSchedReportNotifying.ID` | FK_SumSchRptNtfPln_SchRptNtf |
| 274 | `ToolsNet.SumSchedReportNotifyingSource.SumSchedReportNotifyingID` | `ToolsNet.SumSchedReportNotifying.ID` | FK_SumSchRptNtfSrc_SumScRpNtf |
| 275 | `ToolsNet.SumSchedReportNotifyingTarget.NotifyingTargetID` | `ToolsNet.NotifyingTarget.ID` | FK_SumSchRptNtfTgt_NtfTgt |
| 276 | `ToolsNet.SumSchedReportNotifyingTarget.SumSchedReportNotifyingID` | `ToolsNet.SumSchedReportNotifying.ID` | FK_SumSchRptNtfTgt_SumScRpNtf |
| 277 | `ToolsNet.UnitsStateNotifyingTarget.NotifyingTargetID` | `ToolsNet.NotifyingTarget.ID` | FK_UntStNtfTrg_NtfTrg |
| 278 | `ToolsNet.UnitsStateNotifyingTarget.UnitsStateNotifyingID` | `ToolsNet.UnitsStateNotifying.ID` | FK_UntStNtfTrg_UntStNtf |
| 279 | `ToolsNet.UserContext.UserContextTypeID` | `ToolsNet.UserContextType.ID` | FK_UserContext_UserContextType |
| 280 | `ToolsNet.UserContext.UserID` | `ToolsNet.UserBase.ID` | FK_UserContext_UserBase |
| 281 | `ToolsNet.UserSettings.UserID` | `ToolsNet.UserBase.ID` | FK_UserSettings_UserBase |

**外键覆盖的盲区：** 大量事实表之间是「逻辑关联、无物理外键」，典型如 `ResultIdentification.ResultID`、`ResultToGraph.GraphID`、`ResultToTool.ToolID`（仅后者有 FK）。写 JOIN 前先确认索引：`ResultToTool.ToolID`、`GraphBase.ResultTime`、`Result.ResultDateTime` 是三条最关键的查询路径。

---

# 7 与官方 8.13.0 文档的差异

官方文档 97 张表，现场 265 张。现场有 89 张与文档同名，另有 **176** 张文档未覆盖；文档中 **8 张归档表在现场不存在**（`TighteningResult_Archive` / `PressResult_Archive` / `FluidResult_Archive` / `GraphBase_Archive` / `Graph_Archive` / `ResultIdentifier_Archive` / `ResultIdentification_Archive` / `ArchiveVersion`）——**归档库是独立数据库，本次未调查**。

### 7.1 同表但列数变化（以现场为准）

| 表 | 官方列数 | 现场列数 | 现场行数 | 变化要点 |
|---|---|---|---|---|
| `ACDC.GraphBase` | 16 | 19 | 47,022,446 | 新增 GradientFactor、StepResultIndex、ConnectWithPrevious |
| `ACDC.Graph` | 10 | 2 | 47,021,255 | **8 个冗余列已实际删除**，只剩 ID + GraphValues |
| `ACDC.ResultIdentification` | 3 | 4 | 23,460,185 | 新增 BoltDetailResultID |
| `ACDC.Event` | 7 | 8 | 10,662,063 | 新增 EventGUID |
| `ACDC.JobResult` | 8 | 9 | 6,467,572 | 新增 SequenceJobID |
| `ACDC.ProgramParameter` | 6 | 7 | 130,297 | 新增 ProgramParameterUnitTypeID |
| `ACDC.Program` | 12 | 15 | 24,683 | 新增 Active、DeletedDateTime、Strategy |
| `ACDC.UnitChangeLog` | 16 | 20 | 9,337 | 新增 LogInfo、Active、PlacementOrder、UnitGUID、ControllerType |
| `ACDC.EventCode` | 7 | 8 | 5,053 | 新增 CategoryID、DefaultText |
| `ACDC.ExtraParameterType` | 11 | 12 | 3,316 | 新增 1 列 |
| `ACDC.ErrorInformation` | 5 | 6 | 1,474 | 新增 1 列 |
| `ACDC.ToolToUnit` | 7 | 8 | 1,222 | 新增 ValidTillDateTime（双时态闭环） |
| `ACDC.Tool` | 26 | 29 | 553 | 新增 Sealing、Temperature、ToolGUID |
| `ACDC.ExtraParameterTypeLookup` | 3 | 4 | 480 | 新增 1 列 |
| `ACDC.ToolType` | 3 | 9 | 41 | 从 3 列扩到 9 列 |
| `ACDC.ResultFluid` | 5 | 14 | 0 | 从 5 列扩到 14 列（体积、计算体积、双路压力） |

### 7.2 现场独有表（按行数排序，前 40）

| 表 | 行数 | 列数 | 归入域 |
|---|---|---|---|
| `ACDC.FactsForResult` | 1,588,568 | 8 | 3.8 报表聚合与最新值（Reporting） |
| `ACDC.ResultWithDataHold` | 57,722 | 2 | 3.1 结果主链（Result 族） |
| `TNDC_Legacy.OpenProtocolResultConstraint` | 46,972 | 4 | 5 TNDC_Legacy 旧系统兼容层 |
| `ACDC.TimeLevelDimension` | 23,075 | 5 | 3.8 报表聚合与最新值（Reporting） |
| `TNDC_Legacy.MaintenanceResult` | 4,664 | 7 | 5 TNDC_Legacy 旧系统兼容层 |
| `ACDC.MaintenanceResult` | 3,188 | 7 | 3.11 运维与迁移日志（Log 族） |
| `ACDC.LatestResultPerProgram` | 2,923 | 4 | 3.8 报表聚合与最新值（Reporting） |
| `ACDC.SystemLatestValues` | 2,033 | 4 | 3.8 报表聚合与最新值（Reporting） |
| `ACDC.ArchiveReportingStructure` | 1,190 | 7 | 3.8 报表聚合与最新值（Reporting） |
| `ACDC.ReportStructurePathToUnit` | 964 | 3 | 3.8 报表聚合与最新值（Reporting） |
| `ACDC.MaintenanceLog` | 760 | 7 | 3.11 运维与迁移日志（Log 族） |
| `ACDC.LatestResultPerTool` | 520 | 5 | 3.8 报表聚合与最新值（Reporting） |
| `ACDC.LatestResultPerUnit` | 459 | 4 | 3.8 报表聚合与最新值（Reporting） |
| `ACDC.ResultValueIntegerLookup` | 236 | 4 | 3.2 结果扩展值（ResultValue / ResultStep 族） |
| `ACDC.ResultStepValueIntegerLookup` | 232 | 4 | 3.2 结果扩展值（ResultValue / ResultStep 族） |
| `ACDC.ResultValueSortOrder` | 214 | 5 | 3.2 结果扩展值（ResultValue / ResultStep 族） |
| `ACDC.SystemInfoLog` | 201 | 8 | 3.11 运维与迁移日志（Log 族） |
| `TNDC_Legacy.MaintenanceLog` | 106 | 7 | 5 TNDC_Legacy 旧系统兼容层 |
| `TNDC_Legacy.PowerFocusProgramEnumLookup` | 101 | 4 | 5 TNDC_Legacy 旧系统兼容层 |
| `ACDC.RuleBase` | 96 | 7 | 3.12 基础字典与配置 |
| `ACDC.ParameterSubGrouping` | 42 | 3 | 3.4 程序与限值（Program / ProgramParameter / SPC） |
| `ToolsNet.RuleBase` | 42 | 7 | 4.3 SPC 系数与规则引擎 |
| `ACDC.SystemTypeToReportStructurePath` | 36 | 2 | 3.8 报表聚合与最新值（Reporting） |
| `ACDC.ReportStructurePath` | 31 | 4 | 3.8 报表聚合与最新值（Reporting） |
| `ToolsNet.SystemInfoLog` | 28 | 8 | 4.4 运维与归档目标（ToolsNet 侧） |
| `ToolsNet.XbarRangeCoefficient` | 24 | 4 | 4.3 SPC 系数与规则引擎 |
| `TNDC_Legacy.SystemInfoLog` | 20 | 8 | 5 TNDC_Legacy 旧系统兼容层 |
| `ACDC.ProgramParameterUnitType` | 19 | 3 | 3.4 程序与限值（Program / ProgramParameter / SPC） |
| `ACDC.MigrationLogDetail` | 17 | 10 | 3.11 运维与迁移日志（Log 族） |
| `ACDC.UnitToUnitPart` | 13 | 5 | 3.5 单元与控制器（Unit） |
| `ACDC.UnitPart` | 12 | 5 | 3.5 单元与控制器（Unit） |
| `ToolsNet.UserContext` | 11 | 4 | 4.1 用户、权限与个人化（ToolsNet 应用库） |
| `TNDC_Legacy.MigrationLogDetail` | 10 | 10 | 5 TNDC_Legacy 旧系统兼容层 |
| `ToolsNet.Feature` | 10 | 3 | 4.1 用户、权限与个人化（ToolsNet 应用库） |
| `ACDC.EntityType` | 9 | 3 | 3.12 基础字典与配置 |
| `ACDC.BatchManipulationType` | 7 | 3 | 3.12 基础字典与配置 |
| `ACDC.MigrationLog` | 7 | 7 | 3.11 运维与迁移日志（Log 族） |
| `TNDC_Legacy.MigrationLog` | 7 | 7 | 5 TNDC_Legacy 旧系统兼容层 |
| `ToolsNet.UserContextType` | 7 | 2 | 4.1 用户、权限与个人化（ToolsNet 应用库） |
| `ACDC.HistoryCategory` | 6 | 3 | 3.1 结果主链（Result 族） |

> 完整 176 张独有表见附录 A。**真正有数据、必须纳入开发的只有 8 张**：`FactsForResult`（159 万）、`ResultWithDataHold`（5.8 万）、`OpenProtocolResultConstraint`（4.7 万）、`TimeLevelDimension`（2.3 万）、`MaintenanceResult`（3188）、`LatestResultPerProgram`（2923）、`SystemLatestValues`（2033）、`ArchiveReportingStructure`（1190）。其余是字典、日志或未启用模块。

---

---

# 8 功能启用状态矩阵

这是本文最有实用价值的一节。**表存在不等于功能在用**，下表按模块汇总 265 张表的实际数据状态，可直接用来回答「这套系统到底启用了哪些能力」。

| 功能模块 | 代表表 | 实测数据 | 结论 |
|---|---|---|---|
| 拧紧结果采集 | `Result` / `ResultTightening` | 2345 万 / 2346 万行，2024-10 至今连续 | **全面运行** |
| 曲线采集 | `Graph` / `GraphBase` / `ResultToGraph` | 4702 万 / 4702 万 / 4704 万 | **全面运行**，每结果约 2 条曲线 |
| 结果附加信息 | `ResultExtraInformation` | 7416 万行 | **全面运行**，平均每结果 3.16 份 JSON |
| 事件采集 | `Event` / `EventExtraInformation` | 1066 万 / 1066 万 | **全面运行**，事件参数走 JSON |
| 程序与限值下发 | `Program` / `ProgramParameter` | 2.47 万 / 13.0 万 | **运行**，限值已按类型逐条下发 |
| 单元/控制器管理 | `Unit` / `UnitChangeLog` | 1046 / 9337 | **运行**，含 PF6000 与 PF8 两代 |
| 工具主数据 | `Tool` / `ToolToUnit` | 553 / 1222 | **运行**，含双时态换枪记录 |
| 工具部件与保养 | `ToolPart` / `ToolMaintenance` | 0 / 0 | **未启用** |
| 班次管理 | `Shift` / `ShiftGroup` / `ResultToShift` | 0 | **未启用** |
| 位置管理 | `Position` | 54 行，但 2345 万结果几乎都落同一位置 | **形式存在、实质未用** |
| 设备位置（厂/线/工位） | `DeviceLocation*` / `ResultToDeviceLocation` | 0 | **未启用** |
| SPC 控制图 | `SPCLimits` / `SPCAlarms` / `StatusAlarmNotifyingSpc*` | 0 / 0 / 0 | **未启用**（系数表有数据是软件预置） |
| 报警通知与推送 | `ToolsNet.Notifying*`（31 张）/ `PushMessage*` | 全 0 | **未启用**，邮件/短信通道从未配置 |
| 归档 | `ArchiveTarget` / `Archive*`（16 张） | 全 0；8 张归档表不在本库 | **未启用**，归档库独立部署且未运行 |
| 螺栓级装配（PC 模块） | `Pc*`（16 张） | 全 0 | **未启用**，但表结构完整可用 |
| 报表预聚合 | `FactsForResult` / `Latest*` / `TimeLevelDimension` | 159 万 / 4382 / 2.3 万 | **运行**，聚合在持续计算 |
| 数据保持/隔离 | `ResultWithDataHold` | 5.77 万 | **部分启用** |
| 实体历史快照 | `History` / `HistoryData` / `*ToHistory` | 0 | **未启用** |
| 参考结果比对 | `ResultToReferenceResult` / `ReferenceGraph` | 0 | **未启用** |
| 程序审批 | `ProgramApproval` | 0 | **未启用** |
| 旧控制器兼容 | `OpenProtocol*` | 单元键 8 / 程序键 166 / 结果约束 4.7 万 | **部分启用**，只走 OpenProtocol |
| PF6000 / PF4000 / PowerMACS 键表 | `PF6000*` / `PowerFocus*` / `PowerMacs*` | 全 0 | **未启用** |
| Web 用户与个人化 | `UserBase` / `UserSettings` / `Favourite` | 3 / 2 / 0 | **形同未用** |
| 规则引擎 | `RuleBase` | ACDC 96 + ToolsNet 42 | **有配置**，样例为索引治理 |
| 数据清理 | `MaintenanceLog` / `MaintenanceResult` | 760 / 3188 | **在运行**，按保留天数删历史 |

**从矩阵能直接读出的三件事：**

1. **这是一套「采集完整、分析空白」的系统。** 采集链路（结果/曲线/事件/工具/单元）全部跑满，但所有基于分析的增值功能——SPC 控制图、报警通知、报表推送、归档、螺栓级追溯——一个都没开。后续做质量看板、根因分析，等于从零搭上层，但底层数据是齐的、可信的。
2. **位置维度是最大的数据缺陷。** 54 个位置、2345 万条结果，位置几乎不分层。想做「按工位/按螺栓」的合格率分析，现有数据支撑不了，必须先在控制器侧把 Position 配起来。
3. **PC 模块是现成的螺栓级追溯落点。** 16 张表结构完整（产品/VIN/螺栓/主轴/NOK 原因/操作员），一行代码没写过也一行数据没有，但只要在控制器侧开启并配好，不需要改库就能拿到一车一档。

---

# 9 生产环境可直接执行的查询

### 9.1 产能与合格率（走预聚合，最快）

```sql
-- 近 7 天按单元的结果数与不合格数；FactsForResult 已按 时间×单元×程序×位置×状态 聚合
SELECT u.Name AS 单元, SUM(f.NumberOfResults) AS 结果数,
       SUM(CASE WHEN f.ResultStatusTypeID NOT IN (0,1,20) THEN f.NumberOfResults ELSE 0 END) AS 不合格数
FROM ACDC.FactsForResult f
JOIN ACDC.Unit u ON u.ID = f.UnitID
WHERE f.TimeLevel >= DATEADD(day, -7, GETDATE())
GROUP BY u.Name
ORDER BY 结果数 DESC;
```

### 9.2 单条结果全景（扭矩 + 角度 + 判定 + 程序 + 工具 + 曲线）

```sql
SELECT TOP (100) r.ID AS 结果ID, r.ResultDateTime AS 时间,
       u.Name AS 控制器, p.Name AS 程序, pos.Name AS 位置,
       rt.FinalTorque AS 扭矩_Nm, st.ShortDescription AS 扭矩判定,
       rt.FinalAngle AS 终点角, sa.ShortDescription AS 角度判定,
       rt.RundownAngle AS 贴合角,
       t.SerialNumber AS 枪序列号, gb.GraphTypeID AS 曲线类型,
       gb.AngleFactor, gb.TorqueFactor, gb.SampleTime
FROM ACDC.Result r
JOIN ACDC.ResultTightening rt   ON rt.ResultID = r.ID
LEFT JOIN ACDC.Unit u           ON u.ID = r.UnitID
LEFT JOIN ACDC.Program p        ON p.ID = r.ProgramID
LEFT JOIN ACDC.Position pos     ON pos.ID = r.PositionID
LEFT JOIN ACDC.ResultStatusType st ON st.ID = rt.FinalTorqueStatusID
LEFT JOIN ACDC.ResultStatusType sa ON sa.ID = rt.FinalAngleStatusID
LEFT JOIN ACDC.ResultToTool rtt ON rtt.ResultID = r.ID
LEFT JOIN ACDC.Tool t           ON t.ID = rtt.ToolID
LEFT JOIN ACDC.ResultToGraph rg ON rg.ResultID = r.ID
LEFT JOIN ACDC.GraphBase gb     ON gb.ID = rg.GraphID      -- 注意：指向 GraphBase.ID
WHERE r.ResultDateTime >= DATEADD(day, -1, GETDATE())
ORDER BY r.ResultDateTime DESC;
```

### 9.3 按枪序列号查它在某段时间干了什么

```sql
DECLARE @sn nvarchar(50) = N'C6600859';
SELECT r.ID AS 结果ID, r.ResultDateTime AS 时间, rt.FinalTorque AS 扭矩, rt.FinalAngle AS 角度,
       p.Name AS 程序, u.Name AS 控制器, pos.Name AS 位置
FROM ACDC.Tool t
JOIN ACDC.ResultToTool rtt    ON rtt.ToolID = t.ID
JOIN ACDC.Result r            ON r.ID = rtt.ResultID
JOIN ACDC.ResultTightening rt ON rt.ResultID = r.ID
LEFT JOIN ACDC.Program p      ON p.ID = r.ProgramID
LEFT JOIN ACDC.Unit u         ON u.ID = r.UnitID
LEFT JOIN ACDC.Position pos   ON pos.ID = r.PositionID
WHERE t.SerialNumber = @sn
  AND r.ResultDateTime >= DATEADD(month, -1, GETDATE())
ORDER BY r.ResultDateTime DESC;
```

> 若返回 0 行，说明该结果在 `ResultToTool` 里没有关联（采集时未配工具）。兜底路径见 9.8。

### 9.4 某个程序的上下限（真正回答「限值是多少」）

```sql
SELECT p.Name AS 程序, p.Number AS 程序号, pt.ShortDescription AS 限值类型,
       pp.ParameterValue AS 目标值, pp.LimitLow AS 下限, pp.LimitHigh AS 上限,
       (pp.LimitHigh - pp.LimitLow) / 2.0 AS 半公差, ut.ShortDescription AS 单位
FROM ACDC.ProgramParameter pp
JOIN ACDC.Program p                  ON p.ID = pp.ProgramID
JOIN ACDC.ProgramParameterType pt    ON pt.ID = pp.ProgramParameterTypeID
LEFT JOIN ACDC.ProgramParameterUnitType ut ON ut.ID = pp.ProgramParameterUnitTypeID
WHERE p.Name LIKE N'%90Nm%'
ORDER BY pt.ShortDescription;
```

### 9.5 SPC 控制限（先确认是否启用）

```sql
-- 有行 = 已配置控制限；0 行 = 未启用（现场当前即为此状态）
SELECT COUNT(*) AS 已配置程序数 FROM ACDC.SPCLimits;

SELECT p.Name AS 程序, s.GroupSize AS 子组大小,
       s.TorqueXBarLCL, s.TorqueXBarUCL, s.TorqueRangeLCL, s.TorqueRangeUCL,
       s.AngleXBarLCL, s.AngleXBarUCL, s.AngleRangeLCL, s.AngleRangeUCL,
       s.TorqueXBarCheckFlag, s.TorqueRangeCheckFlag, s.AngleXBarCheckFlag, s.AngleRangeCheckFlag
FROM ACDC.SPCLimits s JOIN ACDC.Program p ON p.ID = s.ProgramID;
```

### 9.6 采集链路健康度（延迟与丢数）

```sql
SELECT u.Name AS 单元, ur.LatestEventReported AS 最后事件, ur.LatestResultReported AS 最后结果,
       DATEDIFF(minute, ur.LatestResultReported, GETDATE()) AS 结果延迟_分钟
FROM ACDC.UnitReporting ur JOIN ACDC.Unit u ON u.ID = ur.UnitID
WHERE u.Active = 1
ORDER BY 结果延迟_分钟 DESC;

-- 采集游标：最新已处理到的消息时间（判断采集服务是否卡住）
SELECT MessageType, SequenceNumber, LatestDateTime FROM ACDC.SystemLatestValues ORDER BY MessageType;

-- 丢包记录：0 行说明链路一直健康
SELECT COUNT(*) AS 丢失段数 FROM ACDC.SystemLostValues;
```

### 9.7 事件分析（报警最多的控制器与代码）

```sql
SELECT TOP (30) u.Name AS 单元, ec.AlarmCode AS 报警码, ec.DefaultText AS 事件文本,
       COUNT(*) AS 次数
FROM ACDC.Event e
JOIN ACDC.Unit u      ON u.ID = e.UnitID
JOIN ACDC.EventCode ec ON ec.ID = e.EventCodeID
WHERE e.EventDateTime >= DATEADD(day, -30, GETDATE())
GROUP BY u.Name, ec.AlarmCode, ec.DefaultText
ORDER BY 次数 DESC;
```

### 9.8 兜底：结果没挂工具时，按控制器 + 时间窗回溯

```sql
SELECT r.ID AS 结果ID, r.ResultDateTime AS 时间, rt.FinalTorque, rt.FinalAngle
FROM ACDC.Tool t
JOIN ACDC.ToolToUnit tu       ON tu.ToolID = t.ID
JOIN ACDC.Result r            ON r.UnitID = tu.UnitID
JOIN ACDC.ResultTightening rt ON rt.ResultID = r.ID
WHERE t.SerialNumber = N'C6600859'
  AND r.ResultDateTime >= tu.ValidFromDateTime
  AND r.ResultDateTime <  ISNULL(tu.ValidTillDateTime, GETDATE())
ORDER BY r.ResultDateTime DESC;
```

> 这条不精确：同一控制器上别的枪的结果会混进来。只用于确认「这条线上有没有数据」，不能当追溯依据。精确追溯必须要求现场在控制器侧配好工具 ID 上送。

### 9.9 表空间占用（估算 Top 20）

```sql
SELECT TOP (20) t.name AS 表名, SUM(p.rows) AS 行数,
       CAST(SUM(a.total_pages) * 8.0 / 1024 AS decimal(10,1)) AS 占用_MB
FROM sys.tables t
JOIN sys.indexes i ON i.object_id = t.object_id
JOIN sys.partitions p ON p.object_id = t.object_id AND p.index_id = i.index_id
JOIN sys.allocation_units a ON a.container_id = p.partition_id
GROUP BY t.name ORDER BY 占用_MB DESC;
```

---

# 附录 A　265 张表总清单

按 schema + 行数排序。**状态**列：有数据 / 空表。

| # | Schema | 表名 | 行数 | 列数 | 主键 | 状态 |
|---|---|---|---|---|---|---|
| 1 | ACDC | `ResultToResultExtraInformation` | 74,199,631 | 3 | ResultID, ExtraInformationTypeID | 有数据 |
| 2 | ACDC | `ResultExtraInformation` | 74,159,879 | 2 | ID | 有数据 |
| 3 | ACDC | `ResultToGraph` | 47,045,290 | 2 | ResultID, GraphID | 有数据 |
| 4 | ACDC | `GraphBase` | 47,022,446 | 19 | ID | 有数据 |
| 5 | ACDC | `Graph` | 47,021,255 | 2 | ID | 有数据 |
| 6 | ACDC | `GraphToGraphExtraInformation` | 46,857,024 | 3 | GraphID, ExtraInformationTypeID | 有数据 |
| 7 | ACDC | `GraphExtraInformation` | 46,849,124 | 2 | ID | 有数据 |
| 8 | ACDC | `ResultToResultIdentifier` | 42,875,365 | 3 | ResultID, ResultIdentifierID | 有数据 |
| 9 | ACDC | `ResultToTool` | 23,460,953 | 2 | ResultID, ToolID | 有数据 |
| 10 | ACDC | `ResultTightening` | 23,460,345 | 8 | ResultID | 有数据 |
| 11 | ACDC | `ResultIdentification` | 23,460,185 | 4 | ResultIdentificationCode | 有数据 |
| 12 | ACDC | `Result` | 23,452,856 | 14 | ID | 有数据 |
| 13 | ACDC | `ResultToJobResult` | 22,780,859 | 2 | ResultID | 有数据 |
| 14 | ACDC | `ResultToErrorInformation` | 21,986,330 | 3 | ResultID, ErrorInformationID | 有数据 |
| 15 | ACDC | `EventToEventExtraInformation` | 10,662,095 | 3 | EventID, ExtraInformationTypeID | 有数据 |
| 16 | ACDC | `EventExtraInformation` | 10,662,080 | 2 | ID | 有数据 |
| 17 | ACDC | `Event` | 10,662,063 | 8 | ID | 有数据 |
| 18 | ACDC | `ResultStepIndex` | 7,237,852 | 2 | ResultID, StepIndex | 有数据 |
| 19 | ACDC | `JobResult` | 6,467,572 | 9 | ID | 有数据 |
| 20 | ACDC | `FactsForResult` | 1,588,568 | 8 | TimeLevelDimension, TimeLevel, UnitID, ProgramID, PositionID, ResultStatusTypeID | 有数据 |
| 21 | ACDC | `ResultValueInteger` | 281,832 | 4 | ID | 有数据 |
| 22 | ACDC | `ResultValueString` | 187,888 | 4 | ID | 有数据 |
| 23 | ACDC | `ProgramParameter` | 130,297 | 7 | ID | 有数据 |
| 24 | ACDC | `ResultValueFloat` | 93,944 | 4 | ID | 有数据 |
| 25 | ACDC | `ResultWithDataHold` | 57,722 | 2 | ResultID | 有数据 |
| 26 | ACDC | `ResultIdentifier` | 57,699 | 4 | ID | 有数据 |
| 27 | ACDC | `UnitToProgram` | 34,241 | 7 | ID | 有数据 |
| 28 | ACDC | `Program` | 24,683 | 15 | ID | 有数据 |
| 29 | ACDC | `TimeLevelDimension` | 23,075 | 5 | TimeLevelDimension, TimeLevel | 有数据 |
| 30 | ACDC | `ProgramData` | 21,047 | 2 | ProgramID | 有数据 |
| 31 | ACDC | `UnitChangeLog` | 9,337 | 20 | ID | 有数据 |
| 32 | ACDC | `EventCode` | 5,053 | 8 | ID | 有数据 |
| 33 | ACDC | `ResultValueType` | 3,475 | 5 | ID | 有数据 |
| 34 | ACDC | `ExtraParameterType` | 3,316 | 12 | ID | 有数据 |
| 35 | ACDC | `MaintenanceResult` | 3,188 | 7 | ID | 有数据 |
| 36 | ACDC | `LatestResultPerProgram` | 2,923 | 4 | OriginalProgramID | 有数据 |
| 37 | ACDC | `ResultStepValueType` | 2,267 | 5 | ID | 有数据 |
| 38 | ACDC | `SystemLatestValues` | 2,033 | 4 | （无） | 有数据 |
| 39 | ACDC | `ErrorInformation` | 1,474 | 6 | ID | 有数据 |
| 40 | ACDC | `ToolToUnit` | 1,222 | 8 | ID | 有数据 |
| 41 | ACDC | `ArchiveReportingStructure` | 1,190 | 7 | ID | 有数据 |
| 42 | ACDC | `Unit` | 1,046 | 16 | ID | 有数据 |
| 43 | ACDC | `UnitReporting` | 984 | 5 | UnitID | 有数据 |
| 44 | ACDC | `ReportStructurePathToUnit` | 964 | 3 | PathID, UnitID | 有数据 |
| 45 | ACDC | `UnitExtraInformation` | 810 | 2 | ID | 有数据 |
| 46 | ACDC | `UnitToUnitExtraInformation` | 810 | 3 | UnitID, ExtraInformationTypeID | 有数据 |
| 47 | ACDC | `MaintenanceLog` | 760 | 7 | ID | 有数据 |
| 48 | ACDC | `Tool` | 553 | 29 | ID | 有数据 |
| 49 | ACDC | `LatestResultPerTool` | 520 | 5 | ToolID | 有数据 |
| 50 | ACDC | `ExtraParameterTypeLookup` | 480 | 4 | ExtraParameterTypeID, ItemValue, ItemValueString | 有数据 |
| 51 | ACDC | `ToolData` | 474 | 2 | ToolID | 有数据 |
| 52 | ACDC | `LatestResultPerUnit` | 459 | 4 | UnitID | 有数据 |
| 53 | ACDC | `ResultValueIntegerLookup` | 236 | 4 | ID | 有数据 |
| 54 | ACDC | `ResultStepValueIntegerLookup` | 232 | 4 | ID | 有数据 |
| 55 | ACDC | `ResultValueSortOrder` | 214 | 5 | ID | 有数据 |
| 56 | ACDC | `SystemInfoLog` | 201 | 8 | （无） | 有数据 |
| 57 | ACDC | `RuleBase` | 96 | 7 | ID | 有数据 |
| 58 | ACDC | `Position` | 54 | 3 | ID | 有数据 |
| 59 | ACDC | `ResultStatusType` | 54 | 3 | ID | 有数据 |
| 60 | ACDC | `ParameterGrouping` | 53 | 3 | ID | 有数据 |
| 61 | ACDC | `EventType` | 48 | 2 | ID | 有数据 |
| 62 | ACDC | `ParameterSubGrouping` | 42 | 3 | ID | 有数据 |
| 63 | ACDC | `SystemType` | 41 | 6 | ID | 有数据 |
| 64 | ACDC | `ToolType` | 41 | 9 | ID | 有数据 |
| 65 | ACDC | `SystemTypeToReportStructurePath` | 36 | 2 | （无） | 有数据 |
| 66 | ACDC | `ReportStructurePath` | 31 | 4 | ID | 有数据 |
| 67 | ACDC | `ProgramParameterType` | 22 | 6 | ID | 有数据 |
| 68 | ACDC | `GraphType` | 20 | 3 | ID | 有数据 |
| 69 | ACDC | `ProgramParameterUnitType` | 19 | 3 | ID | 有数据 |
| 70 | ACDC | `ExtraInformationType` | 18 | 2 | ID | 有数据 |
| 71 | ACDC | `MigrationLogDetail` | 17 | 10 | ID | 有数据 |
| 72 | ACDC | `UnitToUnitPart` | 13 | 5 | ID | 有数据 |
| 73 | ACDC | `UnitPart` | 12 | 5 | ID | 有数据 |
| 74 | ACDC | `EntityType` | 9 | 3 | ID | 有数据 |
| 75 | ACDC | `ProgramType` | 8 | 3 | ID | 有数据 |
| 76 | ACDC | `BatchManipulationType` | 7 | 3 | ID | 有数据 |
| 77 | ACDC | `MigrationLog` | 7 | 7 | ID | 有数据 |
| 78 | ACDC | `HistoryCategory` | 6 | 3 | ID | 有数据 |
| 79 | ACDC | `ResultIdentifierType` | 6 | 5 | ID | 有数据 |
| 80 | ACDC | `ToolPartType` | 5 | 3 | ID | 有数据 |
| 81 | ACDC | `EventCategory` | 4 | 2 | ID | 有数据 |
| 82 | ACDC | `EventLevel` | 4 | 2 | ID | 有数据 |
| 83 | ACDC | `HistoryDataType` | 4 | 3 | ID | 有数据 |
| 84 | ACDC | `JobResultStatusType` | 4 | 3 | ID | 有数据 |
| 85 | ACDC | `RuleGroup` | 4 | 3 | ID | 有数据 |
| 86 | ACDC | `UnitPartType` | 4 | 3 | ID | 有数据 |
| 87 | ACDC | `ErrorPropertyType` | 3 | 2 | ID | 有数据 |
| 88 | ACDC | `UnifiedResultStatusType` | 3 | 3 | ID | 有数据 |
| 89 | ACDC | `ProgramChangedFlag` | 1 | 3 | ID | 有数据 |
| 90 | ACDC | `ReportStructurePathGroup` | 1 | 2 | ID | 有数据 |
| 91 | ACDC | `SystemInfo` | 1 | 7 | DataBaseID | 有数据 |
| 92 | ACDC | `ArchivePositionBase` | 0 | 3 | PositionID | 空表 |
| 93 | ACDC | `ArchiveProgramBase` | 0 | 5 | ProgramID | 空表 |
| 94 | ACDC | `ArchiveSearchLookup` | 0 | 15 | ID | 空表 |
| 95 | ACDC | `ArchiveShiftLookup` | 0 | 7 | ID | 空表 |
| 96 | ACDC | `ArchiveTarget` | 0 | 8 | TargetInfo | 空表 |
| 97 | ACDC | `ArchiveUnitBase` | 0 | 5 | UnitID | 空表 |
| 98 | ACDC | `ArchiveUnitChangeLog` | 0 | 5 | ID | 空表 |
| 99 | ACDC | `ArchiveUnitProgramPosition` | 0 | 4 | ID | 空表 |
| 100 | ACDC | `ControllerBase` | 0 | 10 | ID | 空表 |
| 101 | ACDC | `DeviceLocation` | 0 | 3 | ID | 空表 |
| 102 | ACDC | `DeviceLocationInFactory` | 0 | 5 | ID | 空表 |
| 103 | ACDC | `DeviceLocationInProductVariant` | 0 | 3 | ID | 空表 |
| 104 | ACDC | `EventExtraParameterType` | 0 | 7 | ID | 空表 |
| 105 | ACDC | `EventParameterFloat` | 0 | 4 | ID | 空表 |
| 106 | ACDC | `EventParameterInt` | 0 | 4 | ID | 空表 |
| 107 | ACDC | `EventParameterString` | 0 | 4 | ID | 空表 |
| 108 | ACDC | `EventToEventType` | 0 | 2 | EventID, EventTypeID | 空表 |
| 109 | ACDC | `EventToResult` | 0 | 2 | EventID, ResultID | 空表 |
| 110 | ACDC | `EventToTool` | 0 | 2 | EventID, ToolID | 空表 |
| 111 | ACDC | `EventToToolPart` | 0 | 2 | EventID, ToolPartID | 空表 |
| 112 | ACDC | `ExportLog` | 0 | 8 | ID | 空表 |
| 113 | ACDC | `ExportLogDetail` | 0 | 8 | ID | 空表 |
| 114 | ACDC | `GraphExtraParameterType` | 0 | 7 | ID | 空表 |
| 115 | ACDC | `History` | 0 | 2 | ID | 空表 |
| 116 | ACDC | `HistoryData` | 0 | 8 | ID | 空表 |
| 117 | ACDC | `MeasurementPoint` | 0 | 6 | ID | 空表 |
| 118 | ACDC | `MergeLog` | 0 | 7 | ID | 空表 |
| 119 | ACDC | `MergeLogDetail` | 0 | 12 | ID | 空表 |
| 120 | ACDC | `PcBoltDetailNOKReason` | 0 | 2 | BoltDetailResultID, NOKReasonID | 空表 |
| 121 | ACDC | `PcBoltDetailResult` | 0 | 20 | ID | 空表 |
| 122 | ACDC | `PcBoltDetailResultValueLegacy` | 0 | 9 | BoltDetailResultID | 空表 |
| 123 | ACDC | `PcDevice` | 0 | 13 | ID | 空表 |
| 124 | ACDC | `PcLocation` | 0 | 10 | ID | 空表 |
| 125 | ACDC | `PcNOKReason` | 0 | 4 | ID | 空表 |
| 126 | ACDC | `PcOperator` | 0 | 4 | ID | 空表 |
| 127 | ACDC | `PcOtherAssemblyNOKReason` | 0 | 2 | OtherAssemblyResultID, NOKReasonID | 空表 |
| 128 | ACDC | `PcOtherAssemblyResult` | 0 | 16 | ID | 空表 |
| 129 | ACDC | `PcPRCode` | 0 | 4 | ID | 空表 |
| 130 | ACDC | `PcPRFamily` | 0 | 3 | ID | 空表 |
| 131 | ACDC | `PcProduct` | 0 | 9 | ID | 空表 |
| 132 | ACDC | `PcProductNOKReason` | 0 | 4 | ProductID, NOKReasonID, Timestamp | 空表 |
| 133 | ACDC | `PcProductToPRCode` | 0 | 2 | ProductID, PRCodeID | 空表 |
| 134 | ACDC | `PcResultData` | 0 | 13 | ID | 空表 |
| 135 | ACDC | `PcTighteningResult` | 0 | 16 | ID | 空表 |
| 136 | ACDC | `ProgramApproval` | 0 | 8 | ProgramVersion, ProgramIdentifier, UnitID | 空表 |
| 137 | ACDC | `ProgramExtraParamTypeLookup` | 0 | 3 | ProgramExtraParameterTypeID, ItemValue | 空表 |
| 138 | ACDC | `ProgramExtraParameterType` | 0 | 7 | ID | 空表 |
| 139 | ACDC | `ProgramToMasterProgram` | 0 | 5 | ID | 空表 |
| 140 | ACDC | `ReferenceGraph` | 0 | 4 | ID | 空表 |
| 141 | ACDC | `ReportStructurePathGroupToAD` | 0 | 2 | ReportStructurePathGroupID, ADReference | 空表 |
| 142 | ACDC | `ResultExtraParamTypeLookup` | 0 | 3 | ResultExtraParameterTypeID, ItemValue | 空表 |
| 143 | ACDC | `ResultExtraParameterType` | 0 | 7 | ID | 空表 |
| 144 | ACDC | `ResultFluid` | 0 | 14 | ResultID | 空表 |
| 145 | ACDC | `ResultOtherData` | 0 | 2 | ResultID | 空表 |
| 146 | ACDC | `ResultPress` | 0 | 13 | ResultID | 空表 |
| 147 | ACDC | `ResultStep` | 0 | 6 | ID | 空表 |
| 148 | ACDC | `ResultStepValueFloat` | 0 | 4 | ID | 空表 |
| 149 | ACDC | `ResultStepValueInteger` | 0 | 4 | ID | 空表 |
| 150 | ACDC | `ResultStepValueString` | 0 | 4 | ID | 空表 |
| 151 | ACDC | `ResultToDeviceLocation` | 0 | 2 | ResultID, DeviceLocationID | 空表 |
| 152 | ACDC | `ResultToHistory` | 0 | 3 | ID | 空表 |
| 153 | ACDC | `ResultToReferenceResult` | 0 | 2 | OriginalResultID, ReferenceResultID | 空表 |
| 154 | ACDC | `ResultToShift` | 0 | 2 | ResultID, ShiftID | 空表 |
| 155 | ACDC | `SPCAlarms` | 0 | 11 | ID | 空表 |
| 156 | ACDC | `SPCLimits` | 0 | 18 | ID | 空表 |
| 157 | ACDC | `Shift` | 0 | 5 | ID | 空表 |
| 158 | ACDC | `ShiftGroup` | 0 | 4 | ID | 空表 |
| 159 | ACDC | `ShiftGroupStructure` | 0 | 2 | ParentShiftGroupID, ChildShiftGroupID | 空表 |
| 160 | ACDC | `ShiftToShiftGroup` | 0 | 2 | ShiftID, ShiftGroupID | 空表 |
| 161 | ACDC | `StepValueListLookup` | 0 | 4 | UnitID, ProgramID, StepIndex, ResultStepValueTypeID | 空表 |
| 162 | ACDC | `SystemLostValues` | 0 | 5 | （无） | 空表 |
| 163 | ACDC | `ToolExtraParameterType` | 0 | 7 | ID | 空表 |
| 164 | ACDC | `ToolMaintenance` | 0 | 7 | ID | 空表 |
| 165 | ACDC | `ToolPart` | 0 | 8 | ID | 空表 |
| 166 | ACDC | `ToolPartToHistory` | 0 | 3 | ID | 空表 |
| 167 | ACDC | `ToolToHistory` | 0 | 3 | ID | 空表 |
| 168 | ACDC | `ToolToToolMaintenance` | 0 | 3 | ID | 空表 |
| 169 | ACDC | `ToolToToolPart` | 0 | 6 | ID | 空表 |
| 170 | ACDC | `UnBoundGraph` | 0 | 8 | ID | 空表 |
| 171 | ACDC | `UnBoundReferenceResult` | 0 | 8 | ID | 空表 |
| 172 | ACDC | `UnitLink` | 0 | 2 | UnitID | 空表 |
| 173 | ACDC | `UnitToHistory` | 0 | 3 | ID | 空表 |
| 174 | ACDC | `UnitToMasterUnit` | 0 | 6 | ID | 空表 |
| 175 | TNDC_Legacy | `OpenProtocolResultConstraint` | 46,972 | 4 | ID | 有数据 |
| 176 | TNDC_Legacy | `MaintenanceResult` | 4,664 | 7 | ID | 有数据 |
| 177 | TNDC_Legacy | `PowerFocusProgramParameterType` | 225 | 6 | ID | 有数据 |
| 178 | TNDC_Legacy | `OpenProtocolProgramKeys` | 166 | 5 | ID | 有数据 |
| 179 | TNDC_Legacy | `MaintenanceLog` | 106 | 7 | ID | 有数据 |
| 180 | TNDC_Legacy | `PowerFocusProgramEnumLookup` | 101 | 4 | ID | 有数据 |
| 181 | TNDC_Legacy | `SystemInfoLog` | 20 | 8 | （无） | 有数据 |
| 182 | TNDC_Legacy | `MigrationLogDetail` | 10 | 10 | ID | 有数据 |
| 183 | TNDC_Legacy | `OpenProtocolUnitKeys` | 8 | 5 | ID | 有数据 |
| 184 | TNDC_Legacy | `MigrationLog` | 7 | 7 | ID | 有数据 |
| 185 | TNDC_Legacy | `SystemInfo` | 1 | 7 | DataBaseID | 有数据 |
| 186 | TNDC_Legacy | `OpenProtocolEventConstraint` | 0 | 4 | ID | 空表 |
| 187 | TNDC_Legacy | `PF6000EventConstraint` | 0 | 4 | ID | 空表 |
| 188 | TNDC_Legacy | `PF6000ProgramKeys` | 0 | 5 | ID | 空表 |
| 189 | TNDC_Legacy | `PF6000ProgramVersion` | 0 | 3 | ProgramID | 空表 |
| 190 | TNDC_Legacy | `PF6000ResultConstraint` | 0 | 4 | ID | 空表 |
| 191 | TNDC_Legacy | `PF6000UnitKeys` | 0 | 4 | ID | 空表 |
| 192 | TNDC_Legacy | `PowerFocusEventConstraint` | 0 | 4 | ID | 空表 |
| 193 | TNDC_Legacy | `PowerFocusProgramKeys` | 0 | 6 | ID | 空表 |
| 194 | TNDC_Legacy | `PowerFocusProgramParameter` | 0 | 6 | ID | 空表 |
| 195 | TNDC_Legacy | `PowerFocusProgramVersion` | 0 | 2 | ProgramID | 空表 |
| 196 | TNDC_Legacy | `PowerFocusResultConstraint` | 0 | 4 | ID | 空表 |
| 197 | TNDC_Legacy | `PowerFocusTool` | 0 | 26 | ToolID | 空表 |
| 198 | TNDC_Legacy | `PowerFocusUnitKeys` | 0 | 3 | ID | 空表 |
| 199 | TNDC_Legacy | `PowerMacsEventConstraint` | 0 | 4 | ID | 空表 |
| 200 | TNDC_Legacy | `PowerMacsProgramKeys` | 0 | 6 | ID | 空表 |
| 201 | TNDC_Legacy | `PowerMacsProgramVersion` | 0 | 3 | ProgramID | 空表 |
| 202 | TNDC_Legacy | `PowerMacsRCWithDataHold` | 0 | 2 | PowerMacsResultConstraintID, DataHoldIdentifier | 空表 |
| 203 | TNDC_Legacy | `PowerMacsResultConstraint` | 0 | 4 | ID | 空表 |
| 204 | TNDC_Legacy | `PowerMacsUnitKeys` | 0 | 4 | ID | 空表 |
| 205 | TNDC_Legacy | `RuleBase` | 0 | 7 | ID | 空表 |
| 206 | TNDC_Legacy | `RuleGroup` | 0 | 3 | ID | 空表 |
| 207 | ToolsNet | `RuleBase` | 42 | 7 | ID | 有数据 |
| 208 | ToolsNet | `SystemInfoLog` | 28 | 8 | （无） | 有数据 |
| 209 | ToolsNet | `XbarRangeCoefficient` | 24 | 4 | GroupSize | 有数据 |
| 210 | ToolsNet | `UserContext` | 11 | 4 | ID | 有数据 |
| 211 | ToolsNet | `Feature` | 10 | 3 | ID | 有数据 |
| 212 | ToolsNet | `UserContextType` | 7 | 2 | ID | 有数据 |
| 213 | ToolsNet | `UserBase` | 3 | 4 | ID | 有数据 |
| 214 | ToolsNet | `UserSettings` | 2 | 2 | UserID | 有数据 |
| 215 | ToolsNet | `ApplicationBase` | 1 | 3 | ID | 有数据 |
| 216 | ToolsNet | `RuleGroup` | 1 | 3 | ID | 有数据 |
| 217 | ToolsNet | `SystemInfo` | 1 | 7 | DataBaseID | 有数据 |
| 218 | ToolsNet | `ApplicationSettings` | 0 | 2 | ApplicationID | 空表 |
| 219 | ToolsNet | `ArchiveTarget` | 0 | 7 | TargetInfo | 空表 |
| 220 | ToolsNet | `BoxAnalysisNotifying` | 0 | 3 | ID | 空表 |
| 221 | ToolsNet | `BoxAnalysisNotifyingSource` | 0 | 3 | ID | 空表 |
| 222 | ToolsNet | `BoxAnalysisNotifyingTarget` | 0 | 3 | ID | 空表 |
| 223 | ToolsNet | `DocumentBase` | 0 | 6 | ID | 空表 |
| 224 | ToolsNet | `DocumentData` | 0 | 2 | DocumentBaseID | 空表 |
| 225 | ToolsNet | `EntityComment` | 0 | 7 | ID | 空表 |
| 226 | ToolsNet | `EventNotifying` | 0 | 5 | ID | 空表 |
| 227 | ToolsNet | `EventNotifyingSource` | 0 | 3 | ID | 空表 |
| 228 | ToolsNet | `EventNotifyingTarget` | 0 | 3 | ID | 空表 |
| 229 | ToolsNet | `Favourite` | 0 | 6 | ID | 空表 |
| 230 | ToolsNet | `FeatureToAD` | 0 | 2 | FeatureID, ADReference | 空表 |
| 231 | ToolsNet | `GlobalUserContext` | 0 | 2 | UserContextID | 空表 |
| 232 | ToolsNet | `MaintenanceLog` | 0 | 7 | ID | 空表 |
| 233 | ToolsNet | `MaintenanceResult` | 0 | 7 | ID | 空表 |
| 234 | ToolsNet | `MigrationLog` | 0 | 7 | ID | 空表 |
| 235 | ToolsNet | `MigrationLogDetail` | 0 | 10 | ID | 空表 |
| 236 | ToolsNet | `NokTrendNotifying` | 0 | 8 | ID | 空表 |
| 237 | ToolsNet | `NokTrendNotifyingSource` | 0 | 4 | ID | 空表 |
| 238 | ToolsNet | `NokTrendNotifyingTarget` | 0 | 3 | ID | 空表 |
| 239 | ToolsNet | `NonRptUnitNotifying` | 0 | 5 | ID | 空表 |
| 240 | ToolsNet | `NonRptUnitNotifyingPlan` | 0 | 6 | ID | 空表 |
| 241 | ToolsNet | `NonRptUnitNotifyingTarget` | 0 | 3 | ID | 空表 |
| 242 | ToolsNet | `NotifyingTarget` | 0 | 4 | ID | 空表 |
| 243 | ToolsNet | `ProgramChangeNotifying` | 0 | 5 | ID | 空表 |
| 244 | ToolsNet | `ProgramChangeNotifyingSource` | 0 | 3 | ID | 空表 |
| 245 | ToolsNet | `ProgramChangeNotifyingTarget` | 0 | 3 | ID | 空表 |
| 246 | ToolsNet | `PushMessage` | 0 | 6 | ID | 空表 |
| 247 | ToolsNet | `PushMessageData` | 0 | 2 | PushMessageID | 空表 |
| 248 | ToolsNet | `PushMessageToUser` | 0 | 3 | PushMessageID, UserID | 空表 |
| 249 | ToolsNet | `ScheduledReportNotifying` | 0 | 3 | ID | 空表 |
| 250 | ToolsNet | `ScheduledReportNotifyingPlan` | 0 | 5 | ID | 空表 |
| 251 | ToolsNet | `ScheduledReportNotifyingSource` | 0 | 3 | ID | 空表 |
| 252 | ToolsNet | `ScheduledReportNotifyingTarget` | 0 | 3 | ID | 空表 |
| 253 | ToolsNet | `ServiceLog` | 0 | 7 | ID | 空表 |
| 254 | ToolsNet | `ServiceLogToDocument` | 0 | 2 | ServiceLogID, DocumentBaseID | 空表 |
| 255 | ToolsNet | `StatusAlarmNotifying` | 0 | 6 | ID | 空表 |
| 256 | ToolsNet | `StatusAlarmNotifyingSource` | 0 | 3 | ID | 空表 |
| 257 | ToolsNet | `StatusAlarmNotifyingSpcAlarm` | 0 | 12 | ID | 空表 |
| 258 | ToolsNet | `StatusAlarmNotifyingSpcLimit` | 0 | 18 | ID | 空表 |
| 259 | ToolsNet | `StatusAlarmNotifyingTarget` | 0 | 3 | ID | 空表 |
| 260 | ToolsNet | `SumSchedReportNotifying` | 0 | 5 | ID | 空表 |
| 261 | ToolsNet | `SumSchedReportNotifyingPlan` | 0 | 5 | ID | 空表 |
| 262 | ToolsNet | `SumSchedReportNotifyingSource` | 0 | 4 | ID | 空表 |
| 263 | ToolsNet | `SumSchedReportNotifyingTarget` | 0 | 3 | ID | 空表 |
| 264 | ToolsNet | `UnitsStateNotifying` | 0 | 3 | ID | 空表 |
| 265 | ToolsNet | `UnitsStateNotifyingTarget` | 0 | 3 | ID | 空表 |

---

# 附录 B　判定状态字典（实测值）

### B.1 ResultStatusType（54 种结果状态）

| ID | ShortDescription | LanguageConstant |
|---|---|---|
| -10 | Result filtered NOK | `RESULT_FILTERED_NOK` |
| -1 | <Undefined> | `UNDEFINED` |
| 0 | Result was OK | `OK` |
| 1 | OK But repaired | `OK_REPAIRED` |
| 2 | Result was NOT Ok | `NOK` |
| 3 | Stopped and terminated NOK | `NOK_STOPPED` |
| 4 | NOK by reject management | `NOK_REJECTED` |
| 5 | Result was Low | `LOW` |
| 6 | Result was High | `HIGH` |
| 7 | Free running | `FREE_RUNNING` |
| 8 | Batch increment | `BATCH_INCREMENT` |
| 9 | Batch decrement | `BATCH_DECREMENT` |
| 10 | Cancelled | `CANCELLED` |
| 11 | Batch reset | `BATCH_RESET` |
| 12 | Batch bypass | `BATCH_BYPASS` |
| 13 | Rehit | `REHIT` |
| 14 | Not used | `NOT_USED` |
| 15 | Looseningresult was OK | `LOOSENING_OK` |
| 16 | Looseningresult was NOT OK | `LOOSENING_NOK` |
| 17 | Manual OK | `MANUAL_OK` |
| 18 | Manual NOK | `MANUAL_NOK` |
| 19 | Not yet done | `NOT_YET_DONE` |
| 20 | OK | `OK` |
| 21 | No Limits | `NO_LIMITS` |
| 22 | No Material | `NO_MATERIAL` |
| 23 | Low Volume | `LOW_VOLUME` |
| 24 | High Volume | `HIGH_VOLUME` |
| 25 | Low Pressure | `LOW_PRESSURE` |
| 26 | High Pressure | `HIGH_PRESSURE` |
| 27 | Error | `ERROR` |
| 28 | Program is not allowed | `PROGRAM_NOT_ALLOWED` |
| 29 | Applicator is not allowed | `APPLICATOR_NOT_ALLOWED` |
| 30 | Bead Table is  not allowed | `BEAD_TABLE_NOT_ALLOWED` |
| 31 | Bead Interruption | `BEAD_INTERRUPTION` |
| 32 | Program Parameter(s) is Invalid | `PROGRAM_PARAMETERS_INVALID` |
| 33 | Bead Table Parameter(s)  is Invalid | `BEAD_TABLE_PARAMETERS_INVALID` |
| 34 | Air bubble is detected in Meter1 | `AIR_BUBBLE_DETECTED_METER1` |
| 35 | Air bubble is detected in Meter2 | `AIR_BUBBLE_DETECTED_METER2` |
| 36 | Meter Was Empty | `METER_WAS_EMPTY` |
| 37 | Fault in drive | `DRIVE_FAULT` |
| 38 | Mix Error | `MIX_ERROR` |
| 39 | Low Fluid Fill Level | `LOW_FILL_LEVEL` |
| 40 | Pre Pressure Timeout | `PRE_PRESSURE_TIMEOUT` |
| 41 | Confirm As OK | `CONFIRM_AS_OK` |
| 42 | Confirm As Not OK | `CONFIRM_AS_NOT_OK` |
| 43 | Part Repair | `PART_REPAIR` |
| 44 | Item | `ITEM` |
| 45 | UNKNOWN | `UNKNOWN` |
| 46 | Application OK | `APPLICATION_OK` |
| 47 | Quit OK | `QUIT_OK` |
| 48 | Quit  NIO | `QUIT_NIO` |
| 49 | Quit Repair | `QUIT_REPAIR` |
| 50 | Error  No Quit | `ERROR_NO_QUIT` |
| 51 | Scrapped | `SCRAPPED` |

### B.2 UnifiedResultStatusType（统一三态）

| ID | ShortDescription | LanguageConstant |
|---|---|---|
| 0 | Undefined | `UNIFIED_RESULT_STATUS_TYPE_UNDEFINED` |
| 1 | OK | `UNIFIED_RESULT_STATUS_TYPE_OK` |
| 2 | NOK | `UNIFIED_RESULT_STATUS_TYPE_NOK` |

### B.3 JobResultStatusType（作业状态）

| ID | ShortDescription | LanguageConstant |
|---|---|---|
| 1 | Not completed | `NOT_COMPLETED` |
| 2 | OK | `PF_DLGJOBSTATUS_FORM_STATUS_OK` |
| 3 | NOK | `PF_DLGJOBSTATUS_FORM_STATUS_NOK` |
| 4 | Aborted | `PF_DLGJOBSTATUS_FORM_STATUS_ABORTED` |

---

## 附录 C. Agent 只读取数的可见范围（LLM 白名单契约）

本项目的「拧紧质量分析」由模型自主查库，因此 **模型能碰到的表** != **库里所有的表**。
边界由 `tools/server_tools.py::toolsnet_sql` 一家负责，改这里就等于改模型的权限。

### C.1 工具形态

| 项 | 值 |
|---|---|
| 工具名 | `toolsnet_sql`（注册在 `CUSTOM_TOOLS`，主 Agent 与 `tightening_analyst` 都能调） |
| 参数 | `sql: str`、`max_rows: int = 200`（服务端硬夹到 1~200，忽略传入的大值） |
| 方言 | T-SQL（SQL Server）。**分页必须写 `SELECT TOP (n) ...`**，`LIMIT n` 会直接语法错 |
| 返回 | `{ok, source:"toolsnet", n_rows, truncated, columns, rows, note}` |
| 连接 | `toolsnet_db.query(sql, limit=cap+1)` —— 读已存在的连接池，工具自己不建连 |

### C.2 表白名单（31 张，大小写不敏感，可带 `ACDC.` 前缀）

* 结果主体：`Result` `ResultTightening` `ResultToTool` `ResultStatusType`
  `ResultStep*` `ResultExtraInformation` `ResultToResultExtraInformation`
  `ResultIdentification` `ResultToResultIdentifier` `ErrorInformation`
  `ResultToErrorInformation` `ResultToShift` `ResultToJobResult` `JobResult`
* 枪与程序：`Tool` `ToolType` `ToolToUnit` `Program` `ProgramType`
  `ProgramParameter` `ProgramParameterType` `ProgramData`
* 单元/位置/班次：`Unit` `UnitToProgram` `Position` `Shift*` `ShiftGroup*`

**故意排除**：

| 表 | 排除原因 |
|---|---|
| `TNDC_Legacy`、`master`、其它 schema | 不是本业务域数据，避免越权与误读 |
| `Graph` / `UnBoundGraph` / `EventParameter*` / `*Keys` | 体积大（曲线点、事件原始值），一次查询就能把上下文打爆，且分析价值靠 `ResultTightening` 的终值已够 |

命中排除表时返回 `kind=table_not_allowed`，**在建立连接之前**就拒掉。

### C.3 三条硬约束

1. **只读**：写语句（`INSERT/UPDATE/DELETE/DROP/...`）由连接层的 `readonly` 守卫抛
   `PermissionError`，工具转成 `kind=readonly_guard`。白名单不是唯一防线，两层都要在。
2. **行数**：上限 200 行。截断时 `truncated=true` 并附 `note` —— 模型看到 `truncated`
   必须**先改 SQL 缩小范围**，不能拿前 200 行当全量下结论。
3. **时间**：本库 `ResultDateTime` 最晚到 **2026-12-10**（未来日期），所以任何时间窗
   都必须锚到 `MAX(ResultDateTime)`，不能用 `GETDATE()`。工具不强制这一点，但
   `jac-tightening-spc` / `jac-tightening-tool` 与 `tightening_analyst` 的提示词里都写了。

### C.4 谁在用这条通道

| 使用方 | 关系 |
|---|---|
| 前端「拧紧质量分析」 | 同源服务层 `services/tightening.py`，不经过 LLM |
| 技能 `jac-tightening-spc` | 单枪时间序列 / Cpk / 控制图 / 明细 |
| 技能 `jac-tightening-tool` | 多枪横向体检、Program 限值覆盖、短板排序 |
| 子 Agent `tightening_analyst` | 编排上面两个技能 + `toolsnet_sql` 兜底直查 |

两条通道共用一份服务层与同一套限值判定，所以"模型说的"和"页面显示的"不会打架。

---

*本文由生产库实测数据自动生成，表结构部分与库内元数据逐列一致；业务释义部分基于字段名、外键关系与样例值推断，标注（推断）处请以阿特拉斯官方文档或现场工程师确认为准。*
