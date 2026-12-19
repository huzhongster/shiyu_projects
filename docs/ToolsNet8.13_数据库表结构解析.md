# Atlas Copco ToolsNet 8.13.0 数据库架构解析（Database Schematics）

> 来源文档：**Database schematics – ToolsNet 8.13.0.docx**（PDF 版，29 页，2019-05-03，版本 1.14，状态 Approved）  
> 编制：Spyridon Athanasiou ｜ 适用对象：ToolsNet 8 data collection database（**SQL Server 版**）  
> 本文件由 PDF 逐页转图后多模态识别 + 文字层交叉校验整理，表名、列名、数据类型均按原文照录，未做改写或补充。

## 文档信息

| 项目      | 内容                                            |
| ------- | --------------------------------------------- |
| 产品      | Atlas Copco Industrial Technique – ToolsNet 8 |
| 文档名     | Database schematics – ToolsNet 8.13.0.docx    |
| 版本 / 日期 | 1.14 / 2019-05-03                             |
| 编制人     | Spyridon Athanasiou                           |
| 审批状态    | Approved                                      |
| 对应数据库版本 | 36（见 1.1 变更记录）                                |
| 覆盖范围    | ToolsNet 数据采集库（SQL Server）；Oracle 版仅有数据类型映射表  |
| 源文件页数   | 29 页                                          |

## 阅读说明

1. **原文声明**：本文档第 2 章只描述"重要列"，**并未列出所有列**；完整的列清单来自第 4、5 章的数据库图表（图中每个表框逐列列出）。
2. **模式（Schema）**：图框中表名后括号即模式名，本库出现 **`ACDC`**（采集库主模式）与 **`TNDC_Legacy`**（旧版采集器的映射/键表）。归档库表名无模式后缀。
3. **主键标记**：原文图中以**黄色钥匙图标**标出主键列，本文件转录为"键"列中的 `PK`；无图标者留空。
4. **原文截断**：少数表框因列宽不足，列名在图面上被作者截断显示为 `...`（如 `ValidFromDateTi...`）。本文件按同表其它出现位置或命名规律还原全名，并在表下以脚注标注"原文截断"。
5. **关系（外键）**：原文图中连线只连接表框、不指向具体列，故本文件把"表—表"关系作为原文事实记录，列级外键为按命名约定的**推断**，单独列在附录 B，不与原文混淆。

---

# 1 引言（Introduction）

## 1.1 变更记录（Changes）

| 版本   | 日期         | 作者                  | 变更内容                                                             |
| ---- | ---------- | ------------------- | ---------------------------------------------------------------- |
| 1.2  | 2016-04-22 | Sofi Seljemark      | Initial draft. Database version 23（初稿，数据库版本 23）                  |
| 1.3  | 2016-09-02 | Sofi Seljemark      | Updated for database version 24                                  |
| 1.4  | 2016-09-30 | Sofi Seljemark      | Added Archive database documentation（增加归档库文档）                    |
| 1.5  | 2016-11-09 | Sofi Seljemark      | Updated for database version 25. Added table ResultOtherData     |
| 1.6  | 2017-06-30 | Sofi Seljemark      | Updated for database version 26                                  |
| 1.7  | 2017-06-30 | Sofi Seljemark      | Updated for database version 27. Added shift information（增加班次信息） |
| 1.8  | 2017-06-30 | Sofi Seljemark      | Updated for database version 28                                  |
| 1.9  | 2018-10-09 | Spyridon Athanasiou | Updated for database version 29                                  |
| 1.10 | 2018-10-09 | Spyridon Athanasiou | Updated for database version 30                                  |
| 1.11 | 2018-10-09 | Spyridon Athanasiou | Updated for database version 31                                  |
| 1.12 | 2019-03-26 | Spyridon Athanasiou | Updated for database version 32,33                               |
| 1.13 | 2019-05-03 | Spyridon Athanasiou | Updated for database version 34,35                               |
| 1.14 | 2019-05-03 | Spyridon Athanasiou | Updated for database version 36                                  |

## 1.2 目的（Purpose）

### 1.2.1 使用条款（Terms of use）

本文档仅分发给直接向 Atlas Copco Industrial Technique AB 申请该文档的个人。它**不**随标准 ToolsNet 8 软件包分发。

### 1.2.2 禁止行为（You may not）

- 除随有效的 ToolsNet 8 许可证一同分发外，不得分发本文档；
- 不得删除或修改 Atlas Copco Industrial Technique AB 专有权利的任何声明；
- 不得利用本文档向第三方提供关于数据库或其相关软件内容/功能的培训，但面向持有有效 ToolsNet 8 许可证的雇员与最终用户的培训除外；
- 不得导致或允许对相关软件进行逆向工程、反汇编或反编译；
- 不得从事可能损害 Atlas Copco Industrial Technique AB 或其程序利益的欺骗性或误导性行为。

### 1.2.3 免责声明（Disclaimer）

本文档中的说明已经过仔细核对，被认为是可靠的。Atlas Copco Industrial Technique AB 不对任何不准确之处承担责任，并保留在不另行通知的情况下修改和修订本文档的权利。提供准确可靠的文档始终是 Atlas Copco Industrial Technique AB 的目标。本文档中的任何差异可报告给当地 Atlas Copco Industrial Technique AB 销售公司。

© 2008, 2009, 2010, 2011, 2012 Atlas Copco Industrial Technique AB. All rights reserved.

## 1.3 范围（Scope）

数据库文档覆盖 ToolsNet 数据采集数据库的 **SQL Server 版本**。目前针对 Oracle 版本只有数据类型转换表文档。基本设计相同，但部分表和/或列名可能被修改为更短的名称。

## 1.4 参考文件（References）

原文该表为空（仅保留表头 `Reference / Document / Version`）。

## 1.5 缩略语（Abbreviations）

原文该表为空（仅保留表头 `Abbreviation / Description`）。

---

# 2 表与列说明（Table and column description）

> 原文：本节进一步说明表中**重要列**。**并非表中所有列都会在此呈现。**

## 2.1 单元相关表（Unit tables）

用于识别控制器（controller）的一组表。

**Unit 表**

| 列名                      | 说明（原文译述）                                                   |
| ----------------------- | ---------------------------------------------------------- |
| `SystemType`            | 用于把单元归类为某种系统类型。                                            |
| `Identifier`            | 带名称部分的 UnitIdentifier。在先前版本中用作 identifier。                 |
| `OriginalVersionUnitID` | 本版本不再使用，原因是取消了单元版本化（removal of unit versioning）。           |
| `IsMaster`              | 标识该单元是否为主系统（master system）。                                |
| `MasterUnitID`          | 把单元连接到其主单元。                                                |
| `UnitIdentifier`        | 与名称无关的唯一标识。这是识别单元的新方式。                                     |
| `IP Address`            | 该单元最后一次注册的 IP 地址。存储在 reporting controllers、master units 上。 |

其它相关表：

- `UnitToProgram`：把一个程序连接到一个单元。一个程序可连接多个单元，反之亦然。
- `UnitChangeLog`：按名称与 IP 地址记录单元变更。
- `UnitReporting`：保存 Event 或 Result 最后一次入库的时间。
- `UnitLink`：保存用于在 ToolsNet Web 应用中**可视化合并单元**的链接。

## 2.2 程序（Program）

一个程序版本在 `Program` 表中有一条记录。程序版本存储在不同系统类型各自的版本表中。为识别程序，使用针对具体系统类型的 `ProgramKeys` 表；这些键表定义了某系统类型如何识别一个程序。每种系统类型识别程序版本的方式不同，因此有多个不同的版本表。

**Program 表重要列**

| 列名                         | 说明（原文译述）                                                                      |
| -------------------------- | ----------------------------------------------------------------------------- |
| `OriginalProgramVersionID` | 原始程序版本的 ID。同一程序的所有版本共用同一个 ID。                                                 |
| `Number`                   | 程序编号；若程序未设置编号则为 0。                                                            |
| `ProgramDateTime`          | 程序版本在控制器上创建的时间。                                                               |
| `ProgramTypeID`            | 程序类型，例如 Job 配置、Multistage 配置或普通程序配置。                                          |
| `ProgramIdentifier`        | 供 DataCollectionService 与 CommonDataCollection service 识别程序用，替代程序键表。          |
| `ProgramVersion`           | 程序版本，替代各系统类型专属的版本表；供 DataCollectionService 与 CommonDataCollection service 使用。 |

### 2.2.1 ProgramParameter

程序的限值存储在此表，例如 Angle max limit、Angle min limit。

| 列名                       | 说明                           |
| ------------------------ | ---------------------------- |
| `ProgramParameterTypeID` | 限值类型，例如角度（angle）或扭矩（torque）。 |
| `ParameterValue`         | 该类型的目标值。                     |
| `LimitHigh`              | 该类型的上限。                      |
| `LimitLow`               | 该类型的下限。                      |

### 2.2.2 ProgramToMasterProgram

供 PF4000 用于连接 Multistage 配置与 Job 配置中所包含的程序。

| 列名                | 说明                       |
| ----------------- | ------------------------ |
| `Execution order` | 该程序在配置中的执行顺序。            |
| `Batch size`      | 使用该程序应执行多少次拧紧（result）数量。 |

### 2.2.3 程序版本（Program Version）

每种系统类型有各自的程序版本表，原因是不同系统上版本的定义方式不同：例如 Power Focus 4000 上的版本是 **unix 时间戳**，而 Power Focus 6000 上是 **GUID**。各系统类型存储程序额外参数/字段的方式也不同：Power Focus 4000 使用 `PowerFocusProgramParameter` 表；PowerMACS 把额外信息存储在 `PowerMacsProgramVersion` 表的 `ProgramData` 列中。

## 2.3 位置（Position）

某些系统用 Position 来确定产生结果时工具所处的位置，例如拧紧了哪颗螺栓。每条结果都关联到一个位置；对没有位置信息的系统存在默认的 undefined 值。

## 2.4 事件（Event）

每个事件有一个 `sequenceNumber` 以及在控制器上创建的时间。`EventCode` 表明事件类型与级别。若数据库中不存在该事件代码，则会自动创建。

### 2.4.1 事件参数（Event Parameter）

事件参数分为 int、string、float 三类表，以区分值类型。它们通过 `parameterNumber` 以及所属的 `eventID` 来识别。

## 2.5 结果（Result）

`Result` 表是结果的基础表。每条结果可对应 `ResultTightening`、`ResultPress`、`ResultFluid` 或 `ResultOtherData` 表中的一行。`ResultStatusType` 表明结果是**如何**执行的。`Result` 表中的状态是总体状态，而 `ResultTightening` 中的状态给出扭矩与角度性能的信息。

### 2.5.1 附加信息（Extra information）

- **Data Collection Classic** 把结果附加信息存储在 `ResultValue` 系列表中，按值的数据类型分为 int、string、float 三张表。每个值有 `ResultValueType`，由 `systemTypeID` 与 `ExternalID` 识别。`ResultValueSortOrder` 用于在 Web 界面中把值分组。
- **DataCollectionService 与 CommonDataCollection service** 把附加信息以 **Json** 格式存储在 `ResultExtraInformation` 表中，并通过 `ResultToResultExtraInformation` 与结果关联。

### 2.5.2 步骤信息（Step information）

- **Data Collection Classic**：一条结果可有多个步骤，每步存于 `ResultStep`。每步的参数存于 `ResultStepValue` 系列表，按值类型分为 int、string、float。`ResultStepValueIntegerLookup` 用于把某个参数的特定值翻译为更具描述性的信息，供 Web 界面使用。
- **CommonDataCollection service**：把步骤信息作为某一类型的"结果附加信息"存储。

### 2.5.3 错误信息（Error information）

一条结果可关联多个错误。每个错误由 `ErrorBit` 与系统类型标识。

### 2.5.4 结果标识（ResultIdentifier）

一条结果可有多个标识符。`ResultToResultIdentifier` 把结果连接到标识符，例如车辆识别码（VIN）。一个 `ResultIdentifier` 可连接到多条结果。结果标识符按类型分类，以便不同系统说明各自标识符的类型。

## 2.6 工具（Tool）

工具信息从 `PowerFocusTool` 表迁移到 `Tool` 表，并扩展了列数。额外信息存储在 `ToolExtraInformation` 表。

## 2.7 曲线（Graph）

一条结果可存储多条曲线。曲线可先于结果入库，此时它是一个**未绑定曲线（unbound graph）**，直到结果入库。只要 `ResultToGraph` 表中没有其 ID 的连接，该曲线就被归类为未绑定曲线。曲线数值存储在 `Graph` 表，曲线更多信息存储在 `GraphBase`。随曲线发送的额外信息存储在 `GraphExtrainformation`。曲线类型（`GraphType`）包含曲线类型信息，例如 torque over time。当结果与曲线连接时，在 `ResultToGraph` 表中建立链接。

## 2.8 班次（Shift）

班次可在 ToolsNet Web 应用中设置。当班次存在时，插入的结果会按其完成日期连接到所属班次。

---

# 3 归档数据库（Archive database）

本章描述归档数据库中的表。

## 3.1 结果（Results）

归档结果时，结果按类型分为三张表：`TighteningResult_Archive`、`PressResult_Archive` 与 `FluidResult_Archive`。曲线归档到两张表：`GraphBase_Archive` 存储曲线的全部信息，`Graph_Archive` 存储曲线的数值。`GraphBase_Archive` 中的 `Result ID` 列指向 `TighteningResult_Archive`、`PressResult_Archive` 或 `FluidResult_Archive` 中某张表的 `ID` 列。

结果标识归档到 `ResultIdentifier_Archive`，该表只存储标识符的值及其所属的结果 ID。

## 3.2 版本（Version）

归档数据库的版本存储在 `Version` 表中（图面表名为 `ArchiveVersion`）。它还存储数据库创建时间的信息。

---

# 4 数据库图表（Diagrams）

> 说明：以下为原文第 4 章 ER 图逐表转录。每张表给出**原文出现的全部列**（含数据类型），`PK` 表示原图以黄色钥匙图标标记的主键；同一张表在多页重复出现时内容一致，仅转录一次并注明出现页码。

## 4.1 单元（Unit）— 源文件第 10 页

### `SystemType`（ACDC）

| 列名               | 数据类型          | 键  |
| ---------------- | ------------- | -- |
| ID               | bigint        | PK |
| ShortDescription | nvarchar(100) |    |
| LanguageConstant | nvarchar(100) |    |

### `UnitChangeLog`（ACDC）

| 列名                    | 数据类型          | 键  |
| --------------------- | ------------- | -- |
| ID                    | bigint        | PK |
| ValidFromDateTime     | datetime      |    |
| ValidUntilDateTime    | datetime      |    |
| UnitID                | bigint        |    |
| SystemTypeID          | bigint        |    |
| Name                  | nvarchar(50)  |    |
| Identifier            | nvarchar(100) |    |
| OriginalUnitVersionID | bigint        |    |
| Created               | datetime      |    |
| MasterUnitID          | bigint        |    |
| IsMaster              | bit           |    |
| Comment               | nvarchar(255) |    |
| UnitIdentifier        | nvarchar(255) |    |
| LogInfo               | nvarchar(255) |    |
| IPAddress             | nvarchar(50)  |    |
| UnitSWVersion         | nvarchar(50)  |    |

### `Unit`（ACDC）

| 列名                    | 数据类型          | 键  |
| --------------------- | ------------- | -- |
| ID                    | bigint        | PK |
| SystemTypeID          | bigint        |    |
| Name                  | nvarchar(50)  |    |
| Identifier            | nvarchar(100) |    |
| OriginalUnitVersionID | bigint        |    |
| Created               | datetime      |    |
| MasterUnitID          | bigint        |    |
| IsMaster              | bit           |    |
| Comment               | nvarchar(255) |    |
| UnitIdentifier        | nvarchar(255) |    |
| IPAddress             | nvarchar(50)  |    |
| UnitSWVersion         | nvarchar(50)  |    |

### `UnitToProgram`（ACDC）

| 列名             | 数据类型          | 键  |
| -------------- | ------------- | -- |
| ID             | bigint        | PK |
| UnitID         | bigint        |    |
| ProgramID      | bigint        |    |
| UploadDateTime | datetime      |    |
| Approved       | smallint      |    |
| Comment        | nvarchar(255) |    |
| SafetyCritical | smallint      |    |

### `UnitReporting`（ACDC）

| 列名                             | 数据类型     | 键  |
| ------------------------------ | -------- | -- |
| UnitID                         | bigint   | PK |
| LatestEventReported            | datetime |    |
| LatestResultReported           | datetime |    |
| LatestReportedAsNonReporting   | datetime |    |
| LatestReportedAsSuNonReporting | datetime |    |

### `UnitLink`（ACDC）

| 列名              | 数据类型   | 键  |
| --------------- | ------ | -- |
| UnitID          | bigint | PK |
| UnitIDForNaming | bigint |    |

### `ToolToUnit`（ACDC）

| 列名                | 数据类型     | 键  |
| ----------------- | -------- | -- |
| ID                | bigint   | PK |
| ToolID            | bigint   |    |
| UnitID            | bigint   |    |
| ValidFromDateTime | datetime |    |
| ResultID          | bigint   |    |
| ResultDateTime    | datetime |    |
| PositionID        | bigint   |    |

> 注：原文图面该列显示为 `ValidFromDateTi...`（被截断），据 `UnitChangeLog` 同名列及命名规律还原为 `ValidFromDateTime`。

### `Event`（ACDC）

| 列名                  | 数据类型     | 键  |
| ------------------- | -------- | -- |
| ID                  | bigint   | PK |
| UnitID              | bigint   |    |
| EventSequenceNumber | bigint   |    |
| EventDateTime       | datetime |    |
| EventInsertDateTime | datetime |    |
| Acknowledge         | int      |    |
| EventCodeID         | bigint   |    |


### `Result`（ACDC）

| 列名                   | 数据类型     | 键  |
| -------------------- | -------- | -- |
| ID                   | bigint   | PK |
| ResultStatusTypeID   | bigint   |    |
| ResultSequenceNumber | bigint   |    |
| ResultDateTime       | datetime |    |
| ResultInsertDateTime | datetime |    |
| ProgramID            | bigint   |    |
| UnitID               | bigint   |    |
| PositionID           | bigint   |    |
| JobResultID          | bigint   |    |

**本页表间连线（原图关系）**：`SystemType` → `Unit`；`Unit` → `UnitChangeLog`；`Unit` → `UnitToProgram`；`Unit` → `UnitReporting`；`Unit` → `UnitLink`；`Unit` → `ToolToUnit`；`Unit` → `Event`；`Unit` → `Result`（均为 1:N 方向，主表在左侧）。

## 4.1 单元（续）— 源文件第 11 页：程序键表与 Program

### `Unit`（ACDC）

与第 10 页同一张表，列一致（本页图面 `OriginalUnitVersionID` 被截断显示为 `OriginalUnit...`）。共 12 列：`ID`(PK)、`SystemTypeID`、`Name`、`Identifier`、`OriginalUnitVersionID`、`Created`、`MasterUnitID`、`IsMaster`、`Comment`、`UnitIdentifier`、`IPAddress`、`UnitSWVersion`。

### `UnitToProgram`（ACDC）

与第 10 页一致：`ID`(PK)、`UnitID`、`ProgramID`、`UploadDateTime`、`Approved`、`Comment`、`SafetyCritical`。

### `Program`（ACDC）

| 列名                       | 数据类型          | 键  |
| ------------------------ | ------------- | -- |
| ID                       | bigint        | PK |
| OriginalProgramVersionID | bigint        |    |
| Number                   | int           |    |
| Name                     | nvarchar(50)  |    |
| ProgramDateTime          | datetime      |    |
| Comment                  | nvarchar(255) |    |
| HasParameters            | bit           |    |
| ProgramTypeID            | bigint        |    |
| ProgramIdentifier        | nvarchar(255) |    |
| ProgramVersion           | nvarchar(50)  |    |
| ChangedBy                | nvarchar(30)  |    |
| IsHidden                 | bit           |    |

> 注：本页图面 `OriginalProgramVersionID` 显示为 `OriginalProgr...`，据第 21 页同表完整显示还原。

### `PowerFocusUnitKeys`（TNDC_Legacy）

| 列名               | 数据类型        | 键  |
| ---------------- | ----------- | -- |
| ID               | bigint      | PK |
| StationIPAddress | varchar(15) |    |
| UnitID           | bigint      |    |

### `PowerFocusProgramKeys`（TNDC_Legacy）

| 列名                   | 数据类型   | 键  |
| -------------------- | ------ | -- |
| ID                   | bigint | PK |
| PowerFocusUnitKeysID | bigint |    |
| ProgramNumber        | int    |    |
| SpindleNumber        | int    |    |
| ProgramId            | bigint |    |
| ProgramTypeID        | bigint |    |

### `PowerMacsUnitKeys`（TNDC_Legacy）

| 列名              | 数据类型        | 键  |
| --------------- | ----------- | -- |
| ID              | bigint      | PK |
| SystemIPAddress | varchar(15) |    |
| StationNumber   | int         |    |
| UnitID          | bigint      |    |

### `PowerMacsProgramKeys`（TNDC_Legacy）

| 列名                  | 数据类型        | 键  |
| ------------------- | ----------- | -- |
| ID                  | bigint      | PK |
| PowerMacsUnitKeysID | bigint      |    |
| ProgramName         | varchar(22) |    |
| SpindleNumber       | int         |    |
| BoltNumber          | int         |    |
| ProgramID           | bigint      |    |

### `PF6000UnitKeys`（TNDC_Legacy）

| 列名                   | 数据类型             | 键  |
| -------------------- | ---------------- | -- |
| ID                   | bigint           | PK |
| SystemIdentifier     | uniqueidentifier |    |
| VirtualStationNumber | bigint           |    |
| UnitID               | bigint           |    |

### `PF6000ProgramKeys`（TNDC_Legacy）

| 列名               | 数据类型             | 键  |
| ---------------- | ---------------- | -- |
| ID               | bigint           | PK |
| ProgramID        | bigint           |    |
| PF6000UnitKeysID | bigint           |    |
| ProgramGuid      | uniqueidentifier |    |
| ProgramTypeID    | bigint           |    |

### `OpenProtocolUnitKeys`（TNDC_Legacy）

| 列名            | 数据类型   | 键  |
| ------------- | ------ | -- |
| ID            | bigint | PK |
| SystemType    | int    |    |
| SystemNumber  | int    |    |
| StationNumber | int    |    |
| UnitID        | bigint |    |

### `OpenProtocolProgramKeys`（TNDC_Legacy）

| 列名                     | 数据类型   | 键  |
| ---------------------- | ------ | -- |
| ID                     | bigint | PK |
| OpenProtocolUnitKeysID | bigint |    |
| SpindleNumber          | int    |    |
| ProgramNumber          | int    |    |
| ProgramID              | bigint |    |

**本页表间连线（原图关系）**：`Unit` → `UnitToProgram` → `Program`；`PowerFocusUnitKeys` / `PowerMacsUnitKeys` / `PF6000UnitKeys` / `OpenProtocolUnitKeys` 分别与 `Unit` 及各自 `*ProgramKeys` 相连；`PowerFocusProgramKeys`、`PF6000ProgramKeys` 与 `Program` 相连。

## 4.1.1 单元附加信息（Unit Extra Information）— 源文件第 12 页

### `ExtraInformationType`（ACDC）

| 列名   | 数据类型          | 键  |
| ---- | ------------- | -- |
| ID   | bigint        | PK |
| Name | nvarchar(100) |    |

### `Unit`（ACDC）

12 列，同前（`ID`(PK) … `UnitSWVersion`）。

### `UnitToUnitExtraInformation`（ACDC）

| 列名                     | 数据类型   | 键  |
| ---------------------- | ------ | -- |
| UnitID                 | bigint | PK |
| ExtraInformationTypeID | bigint |    |
| UnitExtraInformationID | bigint |    |

> 注：原图为两列连接表，钥匙图标标在首列 `UnitID` 上，本文件照录。

### `UnitExtraInformation`（ACDC）

| 列名          | 数据类型          | 键  |
| ----------- | ------------- | -- |
| ID          | bigint        | PK |
| Information | nvarchar(MAX) |    |

### `ParameterGrouping`（ACDC）

| 列名               | 数据类型         | 键  |
| ---------------- | ------------ | -- |
| ID               | bigint       | PK |
| GroupIndex       | int          |    |
| LanguageConstant | nvarchar(50) |    |

### `ExtraParameterType`（ACDC）

| 列名                  | 数据类型          | 键  |
| ------------------- | ------------- | -- |
| ID                  | bigint        | PK |
| EntityTypeID        | bigint        |    |
| SystemTypeID        | bigint        |    |
| ParameterIdentity   | nvarchar(255) |    |
| ParameterNumber     | bigint        |    |
| ParameterName       | nvarchar(255) |    |
| ConversionRule      | varchar(30)   |    |
| ShortDescription    | nvarchar(255) |    |
| LanguageConstant    | nvarchar(255) |    |
| ParameterGroupingID | bigint        |    |
| SortOrder           | bigint        |    |

### `ExtraParameterTypeLookup`（ACDC）

| 列名                   | 数据类型          | 键  |
| -------------------- | ------------- | -- |
| ExtraParameterTypeID | bigint        | PK |
| ItemValue            | int           | PK |
| LanguageConstant     | nvarchar(255) |    |

> 注：原图该表两列（`ExtraParameterTypeID`、`ItemValue`）均带钥匙图标，即复合主键。

**本页表间连线（原图关系）**：`Unit` → `UnitToUnitExtraInformation` → `UnitExtraInformation`；`UnitToUnitExtraInformation` 另连 `ExtraInformationType`；`ExtraParameterType` → `ExtraParameterTypeLookup`；`ParameterGrouping` → `ExtraParameterType`。

## 4.2 程序（Program）— 源文件第 13 页

### `ProgramType`（ACDC）

| 列名               | 数据类型          | 键  |
| ---------------- | ------------- | -- |
| ID               | bigint        | PK |
| ShortDescription | nvarchar(100) |    |
| LanguageConstant | nvarchar(100) |    |

### `Program`（ACDC）

| 列名                       | 数据类型          | 键  |
| ------------------------ | ------------- | -- |
| ID                       | bigint        | PK |
| OriginalProgramVersionID | bigint        |    |
| Number                   | int           |    |
| Name                     | nvarchar(50)  |    |
| ProgramDateTime          | datetime      |    |
| Comment                  | nvarchar(255) |    |
| HasParameters            | bit           |    |
| ProgramTypeID            | bigint        |    |
| ProgramIdentifier        | nvarchar(255) |    |
| ProgramVersion           | nvarchar(50)  |    |
| ChangedBy                | nvarchar(30)  |    |
| IsHidden                 | bit           |    |

### `ProgramParameterType`（ACDC）

| 列名                        | 数据类型          | 键  |
| ------------------------- | ------------- | -- |
| ID                        | bigint        | PK |
| ShortDescription          | nvarchar(100) |    |
| Description               | nvarchar(250) |    |
| LanguageConstant          | nvarchar(100) |    |
| LanguageConstantLimitLow  | nvarchar(100) |    |
| LanguageConstantLimitHigh | nvarchar(100) |    |

### `ProgramParameter`（ACDC）

| 列名                     | 数据类型   | 键  |
| ---------------------- | ------ | -- |
| ID                     | bigint | PK |
| ProgramID              | bigint |    |
| ProgramParameterTypeID | bigint |    |
| ParameterValue         | float  |    |
| LimitHigh              | float  |    |
| LimitLow               | float  |    |

### `ProgramData`（ACDC）

| 列名                   | 数据类型          | 键  |
| -------------------- | ------------- | -- |
| ProgramID            | bigint        | PK |
| ProgramConfiguration | nvarchar(MAX) |    |

### `ReferenceGraph`（ACDC）

| 列名               | 数据类型          | 键  |
| ---------------- | ------------- | -- |
| ID               | bigint        | PK |
| ProgramID        | bigint        |    |
| GraphInformation | nvarchar(MAX) |    |
| ResultID         | bigint        |    |

### `Unit`（ACDC）/ `UnitToProgram`（ACDC）/ `Result`（ACDC）

本页重复出现，列与前述一致（`Unit` 12 列、`UnitToProgram` 7 列、`Result` 9 列）。

### `ParameterGrouping`（ACDC）/ `ExtraParameterType`（ACDC）/ `ExtraParameterTypeLookup`（ACDC）

本页重复出现，列与 4.1.1 节一致（分别为 3、11、3 列）。

### `PowerFocusProgramVersion`（TNDC_Legacy）

| 列名             | 数据类型      | 键  |
| -------------- | --------- | -- |
| ProgramID      | —（原图未标类型） | PK |
| ProgramVersion | —（原图未标类型） |    |

> 注：本页 TNDC_Legacy 小框只有 `Column Name` 一列，未给 `Data Type`，本文件照录为"—"。

### `PowerMacsProgramVersion`（TNDC_Legacy）

| 列名             | 数据类型      | 键  |
| -------------- | --------- | -- |
| ProgramID      | —（原图未标类型） | PK |
| ProgramVersion | —（原图未标类型） |    |
| ProgramData    | —（原图未标类型） |    |

### `ProgramExtraParamTypeLookup`（ACDC）

| 列名                          | 数据类型      | 键  |
| --------------------------- | --------- | -- |
| ProgramExtraParameterTypeID | —（原图未标类型） | PK |
| ItemValue                   | —（原图未标类型） |    |
| LanguageConstant            | —（原图未标类型） |    |

### `PowerFocusProgramParameter`（TNDC_Legacy）

| 列名                        | 数据类型      | 键  |
| ------------------------- | --------- | -- |
| ID                        | —（原图未标类型） | PK |
| ProgramID                 | —（原图未标类型） |    |
| PowerFocusParameterTypeID | —（原图未标类型） |    |
| ValueString               | —（原图未标类型） |    |
| ValueInteger              | —（原图未标类型） |    |
| ValueFloat                | —（原图未标类型） |    |

### `PowerFocusProgramParameterType`（TNDC_Legacy）

| 列名                  | 数据类型      | 键  |
| ------------------- | --------- | -- |
| ID                  | —（原图未标类型） | PK |
| ExternalId          | —（原图未标类型） |    |
| ParameterDataType   | —（原图未标类型） |    |
| ParameterGroupingId | —（原图未标类型） |    |
| SortOrder           | —（原图未标类型） |    |
| LanguageConstant    | —（原图未标类型） |    |

**本页表间连线（原图关系）**：`Unit` → `UnitToProgram` → `Program`；`Program` → `ProgramType`、`Program` → `ProgramParameter`、`Program` → `ProgramData`、`Program` → `ReferenceGraph`；`ProgramParameterType` → `ProgramParameter`；`ParameterGrouping` → `ExtraParameterType` → `ExtraParameterTypeLookup`；`Result` 与 `Program`、`Unit`、`ProgramData` 相连；`PowerFocusProgramVersion` / `PowerMacsProgramVersion` 与 `Program` 相连；`PowerFocusProgramParameter` → `PowerFocusProgramParameterType`；`ProgramExtraParamTypeLookup` 与 `Program` 相连。

## 4.3 位置（Position）— 源文件第 14 页

### `Position`（ACDC）

| 列名         | 数据类型         | 键  |
| ---------- | ------------ | -- |
| ID         | bigint       | PK |
| Name       | nvarchar(50) |    |
| Identifier | nvarchar(50) |    |

### `Result`（ACDC）

9 列，同前。连线：`Position` → `Result`（1:N）。

## 4.4 工具（Tool）— 源文件第 14 页

### `ToolType`（ACDC）

| 列名               | 数据类型          | 键  |
| ---------------- | ------------- | -- |
| ID               | smallint      | PK |
| ShortDescription | nvarchar(100) |    |
| LanguageConstant | nvarchar(100) |    |

### `Tool`（ACDC）

| 列名                             | 数据类型          | 键  |
| ------------------------------ | ------------- | -- |
| ID                             | bigint        | PK |
| Identifier                     | nvarchar(50)  |    |
| CustomField                    | nvarchar(255) |    |
| ModelType                      | nvarchar(50)  |    |
| SerialNumber                   | nvarchar(50)  |    |
| TighteningCount                | int           |    |
| ServiceDate                    | datetime      |    |
| CalibrationDate                | datetime      |    |
| LatestUpdatedDate              | datetime      |    |
| ToolTypeID                     | smallint      |    |
| IsManual                       | bit           |    |
| ApplicationSWVersion           | nvarchar(50)  |    |
| BootSWVersion                  | nvarchar(50)  |    |
| TighteningCountSinceService    | int           |    |
| PreviousIdentifier             | nvarchar(50)  |    |
| NormalisationValue             | float         |    |
| CalibrationValue               | float         |    |
| GearRatio                      | float         |    |
| MaxTorque                      | float         |    |
| FullSpeed                      | float         |    |
| ServiceInterval                | int           |    |
| MotorSize                      | int           |    |
| ProductionDate                 | datetime      |    |
| OrderingNumber                 | nvarchar(50)  |    |
| TighteningCountEst             | int           |    |
| TighteningCountSinceServiceEst | int           |    |

### `ToolData`（ACDC）

| 列名              | 数据类型          | 键  |
| --------------- | ------------- | -- |
| ToolID          | bigint        | PK |
| ToolInformation | nvarchar(MAX) |    |

### `ResultToTool`（ACDC）

| 列名       | 数据类型   | 键  |
| -------- | ------ | -- |
| ResultID | bigint | PK |
| ToolID   | bigint |    |

### `ToolToUnit`（ACDC）

| 列名                | 数据类型     | 键  |
| ----------------- | -------- | -- |
| ID                | bigint   | PK |
| ToolID            | bigint   |    |
| UnitID            | bigint   |    |
| ValidFromDateTime | datetime |    |
| ResultID          | bigint   |    |
| ResultDateTime    | datetime |    |
| PositionID        | bigint   |    |

### 本页重复出现的表

`Result`（9 列）、`ParameterGrouping`（3 列）、`ExtraParameterType`（11 列）、`ExtraParameterTypeLookup`（3 列）均与前述一致。

**本页表间连线（原图关系）**：`ToolType` → `Tool`；`Tool` → `ToolData`；`Tool` → `ResultToTool` → `Result`；`Tool` → `ToolToUnit`；`ParameterGrouping` → `ExtraParameterType` → `ExtraParameterTypeLookup`。


## 4.5 班次（Shift）— 源文件第 15 页

### `ShiftGroupStructure`（ACDC）

| 列名                 | 数据类型   | 键  |
| ------------------ | ------ | -- |
| ParentShiftGroupID | bigint | PK |
| ChildShiftGroupID  | bigint | PK |

### `ShiftGroup`（ACDC）

| 列名          | 数据类型          | 键  |
| ----------- | ------------- | -- |
| ID          | bigint        | PK |
| Name        | nvarchar(50)  |    |
| Description | nvarchar(255) |    |
| IsHidden    | bit           |    |

### `ShiftToShiftGroup`（ACDC）

| 列名           | 数据类型   | 键  |
| ------------ | ------ | -- |
| ShiftID      | bigint | PK |
| ShiftGroupID | bigint | PK |

### `Shift`（ACDC）

| 列名             | 数据类型          | 键  |
| -------------- | ------------- | -- |
| ID             | bigint        | PK |
| ShiftStartTime | datetime      |    |
| ShiftEndTime   | datetime      |    |
| Name           | nvarchar(50)  |    |
| Description    | nvarchar(255) |    |

**本页表间连线（原图关系）**：`ShiftGroup` ↔ `ShiftGroupStructure`（父子两级，两条连线）；`ShiftGroup` → `ShiftToShiftGroup`；`Shift` → `ShiftToShiftGroup`。

## 4.6 事件（Event）— 源文件第 16 页

### `Event`（ACDC）

| 列名                  | 数据类型     | 键  |
| ------------------- | -------- | -- |
| ID                  | bigint   | PK |
| UnitID              | bigint   |    |
| EventSequenceNumber | bigint   |    |
| EventDateTime       | datetime |    |
| EventInsertDateTime | datetime |    |
| Acknowledge         | int      |    |
| EventCodeID         | bigint   |    |

### `EventCode`（ACDC）

| 列名               | 数据类型          | 键  |
| ---------------- | ------------- | -- |
| ID               | bigint        | PK |
| SystemTypeID     | bigint        |    |
| AlarmCode        | int           |    |
| DefaultText      | nvarchar(255) |    |
| LanguageConstant | nvarchar(100) |    |
| EventTypeID      | int           |    |
| EventLevelID     | int           |    |

### `EventType`（ACDC）

| 列名               | 数据类型          | 键  |
| ---------------- | ------------- | -- |
| ID               | int           | PK |
| LanguageConstant | nvarchar(100) |    |

### `EventLevel`（ACDC）

| 列名               | 数据类型          | 键  |
| ---------------- | ------------- | -- |
| ID               | int           | PK |
| LanguageConstant | nvarchar(100) |    |

### `SystemType`（ACDC）/ `Unit`（ACDC）

本页重复出现，列与前述一致（3 列 / 12 列）。

**本页表间连线（原图关系）**：`Unit` → `Event`；`Event` → `EventCode`；`SystemType` → `EventCode`；`EventType` → `EventCode`；`EventLevel` → `EventCode`。

## 4.6.1 事件附加信息（Event Extra Information）— 源文件第 17 页

### `EventToEventExtraInformation`（ACDC）

| 列名                      | 数据类型   | 键  |
| ----------------------- | ------ | -- |
| EventID                 | bigint | PK |
| ExtraInformationTypeID  | bigint |    |
| EventExtraInformationID | bigint |    |

### `EventExtraInformation`（ACDC）

| 列名          | 数据类型          | 键  |
| ----------- | ------------- | -- |
| ID          | bigint        | PK |
| Information | nvarchar(MAX) |    |

### `EventParameterFloat`（ACDC）

| 列名              | 数据类型   | 键  |
| --------------- | ------ | -- |
| ID              | bigint | PK |
| EventID         | bigint |    |
| ParameterNumber | int    |    |
| ItemValue       | float  |    |

### `EventParameterInt`（ACDC）

| 列名              | 数据类型   | 键  |
| --------------- | ------ | -- |
| ID              | bigint | PK |
| EventID         | bigint |    |
| ParameterNumber | int    |    |
| ItemValue       | int    |    |

### `EventParameterString`（ACDC）

| 列名              | 数据类型         | 键  |
| --------------- | ------------ | -- |
| ID              | bigint       | PK |
| EventID         | bigint       |    |
| ParameterNumber | int          |    |
| ItemValue       | nvarchar(50) |    |

### 本页重复出现的表

`Event`（7 列）、`ExtraInformationType`（2 列）、`ParameterGrouping`（3 列）、`ExtraParameterType`（11 列）、`ExtraParameterTypeLookup`（3 列）。

**本页表间连线（原图关系）**：`Event` → `EventToEventExtraInformation` → `EventExtraInformation`；`EventToEventExtraInformation` 另连 `ExtraInformationType`；`Event` → `EventParameterFloat` / `EventParameterInt` / `EventParameterString`；`ParameterGrouping` → `ExtraParameterType` → `ExtraParameterTypeLookup`。

## 4.6.2 事件与结果/工具的关联（Event Connected To）— 源文件第 18 页

### `EventToTool`（ACDC）

| 列名      | 数据类型   | 键  |
| ------- | ------ | -- |
| EventID | bigint | PK |
| ToolID  | bigint | PK |

### `EventToResult`（ACDC）

| 列名       | 数据类型   | 键  |
| -------- | ------ | -- |
| EventID  | bigint | PK |
| ResultID | bigint | PK |

### 本页重复出现的表

`Event`（7 列）、`Tool`（26 列）、`Result`（9 列），与前述一致。

**本页表间连线（原图关系）**：`Event` → `EventToTool` → `Tool`；`Event` → `EventToResult` → `Result`。

## 4.7 曲线（Graph）— 源文件第 19 页

### `UnBoundGraph`（ACDC）

| 列名             | 数据类型          | 键  |
| -------------- | ------------- | -- |
| ID             | bigint        | PK |
| GraphTypeID    | bigint        |    |
| SampleTime     | real          |    |
| AngleOffset    | real          |    |
| GraphValues    | image         |    |
| ResultTime     | datetime      |    |
| SequenceNumber | bigint        |    |
| StringKey      | nvarchar(100) |    |

> **NOTE!（原文）**：*Not used table (to be dropped in later release)* —— 该表已不再使用，后续版本将删除。

### `GraphType`（ACDC）

| 列名               | 数据类型          | 键  |
| ---------------- | ------------- | -- |
| ID               | bigint        | PK |
| ShortDescription | nvarchar(100) |    |
| LanguageConstant | nvarchar(100) |    |

### `GraphBase`（ACDC）

| 列名                | 数据类型          | 键  |
| ----------------- | ------------- | -- |
| ID                | bigint        | PK |
| GraphTypeID       | bigint        |    |
| StringKey         | nvarchar(255) |    |
| SequenceNumber    | bigint        |    |
| ResultTime        | datetime      |    |
| SampleTime        | real          |    |
| AngleOffset       | real          |    |
| AngleFactor       | float         |    |
| TorqueFactor      | float         |    |
| StartTime         | real          |    |
| EndTime           | real          |    |
| AngleLimitOffset  | float         |    |
| TorqueLimitOffset | float         |    |
| MinLimit          | float         |    |
| MaxLimit          | float         |    |
| CurrentFactor     | float         |    |

### `Graph`（ACDC）

| 列名           | 数据类型   | 键  |
| ------------ | ------ | -- |
| ID           | bigint | PK |
| ResultID     | bigint |    |
| GraphTypeID  | bigint |    |
| SampleTime   | real   |    |
| AngleOffset  | real   |    |
| GraphValues  | image  |    |
| AngleFactor  | float  |    |
| TorqueFactor | float  |    |
| StartTime    | real   |    |
| EndTime      | real   |    |

> **NOTE!（原文）**：*Not used columns in Graph (to be dropped in later release)* —— `Graph` 表中以下列已不再使用，后续版本将删除：  
> `- ResultID` ｜ `- GraphTypeID` ｜ `- SamplteTime` ｜ `- AmgleOffset` ｜ `- AngleFacrot` ｜ `- TorqueFactor` ｜ `- StartTime` ｜ `- EndTime`  
> （原文此处有拼写笔误：`SamplteTime`、`AmgleOffset`、`AngleFacrot`，实际列名为 `SampleTime`、`AngleOffset`、`AngleFactor`，照录以保持原貌。）

### `ResultToGraph`（ACDC）

| 列名       | 数据类型   | 键  |
| -------- | ------ | -- |
| ResultID | bigint | PK |
| GraphID  | bigint | PK |

### `Result`（ACDC）

9 列，同前。

**本页表间连线（原图关系）**：`GraphType` → `GraphBase`；`GraphType` → `Graph`；`Result` → `ResultToGraph` → `Graph`；`ResultToGraph` 另与 `GraphBase` 相连。

## 4.7.1 曲线附加信息（Graph Extra Information）— 源文件第 20 页

### `GraphToGraphExtraInformation`（ACDC）

| 列名                      | 数据类型   | 键  |
| ----------------------- | ------ | -- |
| GraphID                 | bigint | PK |
| ExtraInformationTypeID  | bigint |    |
| GraphExtraInformationID | bigint |    |

### `GraphExtraInformation`（ACDC）

| 列名          | 数据类型          | 键  |
| ----------- | ------------- | -- |
| ID          | bigint        | PK |
| Information | nvarchar(MAX) |    |

### `MeasurementPoint`（ACDC）

| 列名      | 数据类型          | 键  |
| ------- | ------------- | -- |
| ID      | bigint        | PK |
| GraphID | bigint        |    |
| Name    | nvarchar(100) |    |
| Time    | real          |    |
| Torque  | real          |    |
| Angle   | real          |    |

### 本页重复出现的表

`GraphBase`（16 列）、`Graph`（10 列）、`ExtraInformationType`（2 列）、`ExtraParameterType`（11 列）、`ExtraParameterTypeLookup`（3 列）。

`ParameterGrouping`（3 列）：本页图面第 3 列显示为 `LanguageConsta...`（截断），依据同表其它页完整显示还原为 `LanguageConstant`，类型 `nvarchar(50)`。

**本页表间连线（原图关系）**：`GraphBase` → `GraphToGraphExtraInformation` → `GraphExtraInformation`；`GraphToGraphExtraInformation` 另连 `ExtraInformationType`；`Graph` → `MeasurementPoint`；`ParameterGrouping` → `ExtraParameterType` → `ExtraParameterTypeLookup`。

## 4.8 结果（Result）— 源文件第 21 页

### `ResultIdentification`（ACDC）

| 列名                       | 数据类型             | 键  |
| ------------------------ | ---------------- | -- |
| ResultIdentificationCode | uniqueidentifier | PK |
| ResultID                 | bigint           |    |
| InsertDateTime           | datetime         |    |

### `ResultTightening`（ACDC）

| 列名                   | 数据类型   | 键  |
| -------------------- | ------ | -- |
| ResultID             | bigint | PK |
| FinalAngle           | float  |    |
| FinalTorque          | float  |    |
| FinalAngleStatusID   | bigint |    |
| FinalTorqueStatusID  | bigint |    |
| RundownAngle         | float  |    |
| RundownAngleStatusID | bigint |    |
| NumberOfPulses       | int    |    |

### `ResultPress`（ACDC）

| 列名                            | 数据类型   | 键  |
| ----------------------------- | ------ | -- |
| ResultID                      | bigint | PK |
| FinalForce                    | float  |    |
| FinalStroke                   | float  |    |
| MeasuredVelocity              | real   |    |
| CycleTime                     | real   |    |
| InsertionStartPosition        | real   |    |
| InsertionEnd                  | real   |    |
| FinalForceStatusID            | bigint |    |
| FinalStrokeStatusID           | bigint |    |
| MeasuredVelocityStatusTypeID  | bigint |    |
| CycleTimeStatusTypeID         | bigint |    |
| InsertionStartPosStatusTypeID | bigint |    |
| InsertionEndStatusTypeID      | bigint |    |

### `ResultFluid`（ACDC）

| 列名                       | 数据类型   | 键  |
| ------------------------ | ------ | -- |
| ResultID                 | bigint | PK |
| VacuumCheckLevel         | float  |    |
| VacuumCheckLevelStatusID | bigint |    |
| FluidFillLevel           | float  |    |
| FluidFillLevelStatusID   | bigint |    |

### `ResultOtherData`（ACDC）

| 列名                | 数据类型          | 键  |
| ----------------- | ------------- | -- |
| ResultID          | bigint        | PK |
| ResultInformation | nvarchar(MAX) |    |

### `ResultStatusType`（ACDC）

| 列名               | 数据类型         | 键  |
| ---------------- | ------------ | -- |
| ID               | bigint       | PK |
| ShortDescription | nvarchar(50) |    |
| LanguageConstant | nvarchar(50) |    |

### 本页重复出现的表

`Unit`（12 列）、`Program`（12 列）、`Position`（3 列）、`Result`（9 列），与前述一致。

**本页表间连线（原图关系）**：`Unit` → `Result`；`Program` → `Result`；`Position` → `Result`；`Result` → `ResultIdentification`；`Result` → `ResultTightening`；`Result` → `ResultPress`；`Result` → `ResultFluid`；`Result` → `ResultOtherData`；`ResultTightening` / `ResultPress` / `ResultFluid` 的多个状态列分别连到 `ResultStatusType`；`ResultStatusType` 亦与 `Result` 相连。

## 4.8.1 结果附加信息（Result Extra Information）— 源文件第 22 页

### `ResultToResultExtraInformation`（ACDC）

| 列名                       | 数据类型   | 键  |
| ------------------------ | ------ | -- |
| ResultID                 | bigint | PK |
| ExtraInformationTypeID   | bigint |    |
| ResultExtraInformationID | bigint |    |

### `ResultExtraInformation`（ACDC）

| 列名          | 数据类型          | 键  |
| ----------- | ------------- | -- |
| ID          | bigint        | PK |
| Information | nvarchar(MAX) |    |

### `ResultValueFloat`（ACDC）

| 列名                | 数据类型   | 键  |
| ----------------- | ------ | -- |
| ID                | bigint | PK |
| ResultID          | bigint |    |
| ResultValueTypeID | bigint |    |
| ItemValue         | float  |    |

### `ResultValueInteger`（ACDC）

| 列名                | 数据类型   | 键  |
| ----------------- | ------ | -- |
| ID                | bigint | PK |
| ResultID          | bigint |    |
| ResultValueTypeID | bigint |    |
| ItemValue         | int    |    |

### `ResultValueString`（ACDC）

| 列名                | 数据类型         | 键  |
| ----------------- | ------------ | -- |
| ID                | bigint       | PK |
| ResultID          | bigint       |    |
| ResultValueTypeID | bigint       |    |
| ItemValue         | nvarchar(50) |    |

### `ResultValueType`（ACDC）

| 列名               | 数据类型           | 键  |
| ---------------- | -------------- | -- |
| ID               | bigint         | PK |
| SystemTypeID     | bigint         |    |
| ExternalID       | int            |    |
| ShortDescription | nvarchar(1000) |    |
| LanguageConstant | nvarchar(1000) |    |

### 本页重复出现的表

`Result`（9 列）、`ExtraInformationType`（2 列）、`ParameterGrouping`（3 列）、`ExtraParameterType`（11 列）、`ExtraParameterTypeLookup`（3 列）。

**本页表间连线（原图关系）**：`Result` → `ResultToResultExtraInformation` → `ResultExtraInformation`；`ResultToResultExtraInformation` 另连 `ExtraInformationType`；`Result` → `ResultValueFloat` / `ResultValueInteger` / `ResultValueString`，三者均连到 `ResultValueType`；`ParameterGrouping` → `ExtraParameterType` → `ExtraParameterTypeLookup`。

## 4.8.2 结果步骤信息（Result Step Information）— 源文件第 23 页

### `ResultStepIndex`（ACDC）

| 列名        | 数据类型   | 键  |
| --------- | ------ | -- |
| ResultID  | bigint | PK |
| StepIndex | int    |    |


### `ResultStep`（ACDC）

| 列名            | 数据类型   | 键  |
| ------------- | ------ | -- |
| ID            | bigint | PK |
| StepIndex     | int    |    |
| StepLevel     | int    |    |
| LevelSequence | int    |    |
| ResultID      | bigint |    |
| ResultStepID  | bigint |    |

### `ResultStepValueFloat`（ACDC）

| 列名                    | 数据类型   | 键  |
| --------------------- | ------ | -- |
| ID                    | bigint | PK |
| ResultStepID          | bigint |    |
| ResultStepValueTypeID | bigint |    |
| StepItemValue         | float  |    |

### `ResultStepValueInteger`（ACDC）

| 列名                    | 数据类型   | 键  |
| --------------------- | ------ | -- |
| ID                    | bigint | PK |
| ResultStepID          | bigint |    |
| ResultStepValueTypeID | bigint |    |
| StepItemValue         | int    |    |

### `ResultStepValueString`（ACDC）

| 列名                    | 数据类型         | 键  |
| --------------------- | ------------ | -- |
| ID                    | bigint       | PK |
| ResultStepID          | bigint       |    |
| ResultStepValueTypeID | bigint       |    |
| StepItemValue         | nvarchar(50) |    |

### `ResultStepValueType`（ACDC）

| 列名               | 数据类型          | 键  |
| ---------------- | ------------- | -- |
| ID               | bigint        | PK |
| ExternalID       | int           |    |
| ShortDescription | nvarchar(100) |    |
| LanguageConstant | nvarchar(100) |    |
| SystemTypeID     | bigint        |    |

### 本页重复出现的表

`Result`（9 列）、`ExtraInformationType`（2 列）、`ResultToResultExtraInformation`（3 列）、`ResultExtraInformation`（2 列）、`ParameterGrouping`（3 列）、`ExtraParameterType`（11 列）、`ExtraParameterTypeLookup`（3 列）。

**本页表间连线（原图关系）**：`Result` → `ResultStepIndex`；`Result` → `ResultStep`；`Result` → `ResultToResultExtraInformation` → `ResultExtraInformation`；`ResultStep` → `ResultStepValueFloat` / `ResultStepValueInteger` / `ResultStepValueString`，三者均连到 `ResultStepValueType`；`ParameterGrouping` → `ExtraParameterType` → `ExtraParameterTypeLookup`。

## 4.8.3 结果参考结果（Result ReferenceResult）— 源文件第 24 页

### `ResultToReferenceResult`（ACDC）

| 列名                | 数据类型   | 键  |
| ----------------- | ------ | -- |
| OriginalResultID  | bigint | PK |
| ReferenceResultID | bigint |    |

### `UnBoundReferenceResult`（ACDC）

| 列名                   |   | 数据类型          | 键  |
| -------------------- | - | ------------- | -- |
| ID                   |   | bigint        | PK |
| OriginalResultID     |   | bigint        |    |
| UnitIdentifier       |   | nvarchar(255) |    |
| ProgramIdentifier    |   | nvarchar(255) |    |
| ProgramVersion       |   | nvarchar(50)  |    |
| PositionIdentifier   |   | nvarchar(50)  |    |
| ResultSequenceNumber |   | bigint        |    |
| ResultDateTime       |   | datetime      |    |

### `Result`（ACDC）

9 列，同前。

**本页表间连线（原图关系）**：`Result` → `ResultToReferenceResult`；`Result` → `UnBoundReferenceResult`（两条连线分别对应 `ID` 与 `ResultSequenceNumber`/`ResultDateTime` 方向）。

## 4.8.4 结果的关联表（Result ConnectedTo）— 源文件第 25 页

### `ResultToErrorInformation`（ACDC）

| 列名                 | 数据类型   | 键  |
| ------------------ | ------ | -- |
| ResultID           | bigint | PK |
| ErrorInformationID | bigint |    |
| SortOrder          | int    |    |

### `ErrorInformation`（ACDC）

| 列名               | 数据类型          | 键  |
| ---------------- | ------------- | -- |
| ID               | bigint        | PK |
| ErrorBit         | int           |    |
| ShortDescription | nvarchar(100) |    |
| LanguageCOnstant | nvarchar(100) |    |
| SystemTypeID     | bigint        |    |

> 注：原文该列名写作 `LanguageCOnstant`（大写 O），与其它表的 `LanguageConstant` 不一致，照录。

### `ResultToResultIdentifier`（ACDC）

| 列名                 | 数据类型   | 键  |
| ------------------ | ------ | -- |
| ResultID           | bigint | PK |
| ResultIdentifierID | bigint |    |
| SortOrder          | int    |    |

### `ResultIdentifier`（ACDC）

| 列名                     | 数据类型           | 键  |
| ---------------------- | -------------- | -- |
| ID                     | bigint         | PK |
| Identifier             | nvarchar(1024) |    |
| ResultIdentifierTypeID | bigint         |    |
| IdentifierCheckSum     | bigint         |    |

### `ResultToJobResult`（ACDC）

| 列名          | 数据类型   | 键  |
| ----------- | ------ | -- |
| ResultID    | bigint | PK |
| JobResultID | bigint |    |

### `JobResult`（ACDC）

| 列名                    | 数据类型          | 键  |
| --------------------- | ------------- | -- |
| ID                    | bigint        | PK |
| ProgramID             | bigint        |    |
| SequenceNumber        | bigint        |    |
| JobStartTime          | datetime      |    |
| JobEndTime            | datetime      |    |
| JobResultStatusTypeID | bigint        |    |
| UnitID                | bigint        |    |
| JobResultIdentifier   | nvarchar(255) |    |

> 注：原图该列显示为 `JobResultStatusT...`（截断），据命名规律与 `ResultStatusType` 对应关系还原为 `JobResultStatusTypeID`。

### `ResultToShift`（ACDC）

| 列名       | 数据类型   | 键  |
| -------- | ------ | -- |
| ResultID | bigint | PK |
| ShiftID  | bigint |    |

### 本页重复出现的表

`Result`（9 列）、`Tool`（26 列）、`GraphBase`（16 列）、`Shift`（5 列）、`ResultToGraph`（2 列）、`ResultToTool`（2 列）、`ResultToResultExtraInformation`（3 列）、`ResultExtraInformation`（2 列），与前述一致。

**本页表间连线（原图关系）**：`Result` → `ResultToErrorInformation` → `ErrorInformation`；`Result` → `ResultToTool` → `Tool`；`Result` → `ResultToResultIdentifier` → `ResultIdentifier`；`Result` → `ResultToGraph` → `GraphBase`；`Result` → `ResultToJobResult` → `JobResult`；`Result` → `ResultToResultExtraInformation` → `ResultExtraInformation`；`Result` → `ResultToShift` → `Shift`。

# 5 归档数据库图表（Archive database diagrams）

> 归档库表名不带模式前缀；原图中这些表**未标主键钥匙图标**，故"键"列均为空。

## 5.1 结果（Result）— 源文件第 26 页

### `ArchiveSearchLookup`

| 列名                         | 数据类型          |
| -------------------------- | ------------- |
| ID                         | bigint        |
| Path                       | nvarchar(500) |
| SystemTypeID               | bigint        |
| SystemTypeLanguageConstant | nvarchar(100) |
| UnitID                     | bigint        |
| UnitName                   | nvarchar(100) |
| OriginalUnitID             | bigint        |
| OriginalUnitName           | nvarchar(100) |
| ProgramID                  | bigint        |
| ProgramName                | nvarchar(100) |
| OriginalProgramID          | bigint        |
| OriginalProgramName        | nvarchar(100) |
| PositionID                 | bigint        |
| PositionName               | nvarchar(100) |
| PositionIdentifier         | nvarchar(50)  |

### `TighteningResult_Archive`

| 列名                           | 数据类型         |
| ---------------------------- | ------------ |
| ID                           | bigint       |
| RDT_YYYYMMDD                 | int          |
| ResultDateTime               | datetime     |
| SearchLookup_REF             | bigint       |
| ResultStatusTypeID           | bigint       |
| ResultStatusLanguageConstant | nvarchar(50) |
| FinalAngle                   | float        |
| FinalAngleLimitLow           | float        |
| FinalAngleLimitHigh          | float        |
| FinalAngleLanguageConstant   | nvarchar(50) |
| FinalTorque                  | float        |
| FinalTorqueLimitLow          | float        |
| FinalTorqueLimitHigh         | float        |
| FinalTorqueLanguageConstant  | nvarchar(50) |
| RundownAngle                 | float        |
| RundownAngleLimitLow         | float        |
| RundownAngleLimitHigh        | float        |
| RundownAngleLanguageConstant | nvarchar(50) |
| NumberOfPulses               | int          |

### `PressResult_Archive`

| 列名                           | 数据类型         |
| ---------------------------- | ------------ |
| ID                           | bigint       |
| RDT_YYYYMMDD                 | int          |
| ResultDateTime               | datetime     |
| SearchLookup_REF             | bigint       |
| ResultStatusTypeID           | bigint       |
| ResultStatusLanguageConstant | nvarchar(50) |
| FinalForce                   | float        |
| FinalForceLimitLow           | float        |
| FinalForceLimitHigh          | float        |
| FinalForceLanguageConstant   | nvarchar(50) |
| FinalStroke                  | float        |
| FinalStrokeLimitLow          | float        |
| FinalStrokeLimitHigh         | float        |
| FinalStrokeLanguageConstant  | nvarchar(50) |

### `FluidResult_Archive`

| 列名                           | 数据类型         |
| ---------------------------- | ------------ |
| ID                           | bigint       |
| RDT_YYYYMMDD                 | int          |
| ResultDateTime               | datetime     |
| SearchLookup_REF             | bigint       |
| ResultStatusTypeID           | bigint       |
| ResultStatusLanguageConstant | nvarchar(50) |
| VacuumCheckLevel             | float        |
| VacuumCheckLevelLimitLow     | float        |
| VacuumCheckLevelLimitHigh    | float        |
| VacuumCheckLevelLangConstant | nvarchar(50) |
| FluidFillLevel               | float        |
| FluidFillLevelLimitLow       | float        |
| FluidFillLevelLimitHigh      | float        |
| FluidFillLevelLangConstant   | nvarchar(50) |

## 5.2 曲线（Graph）— 源文件第 27 页

### `GraphBase_Archive`

| 列名                        | 数据类型          |
| ------------------------- | ------------- |
| ID                        | bigint        |
| RDT_YYYYMMDD              | int           |
| ResultID                  | bigint        |
| GraphTypeID               | bigint        |
| GraphTypeLanguageConstant | nvarchar(100) |
| SampleTime                | real          |
| AngleOffset               | real          |
| AngleFactor               | float         |
| TorqueFactor              | float         |
| StartTime                 | real          |
| EndTime                   | real          |
| AngleLimitOffset          | float         |
| TorqueLimitOffset         | float         |

### `Graph_Archive`

| 列名          | 数据类型   |
| ----------- | ------ |
| ID          | bigint |
| GraphValues | image  |

### 本页重复出现的表

`TighteningResult_Archive`（19 列）、`PressResult_Archive`（14 列）、`FluidResult_Archive`（14 列），与 5.1 节一致。

**本页关系**：`GraphBase_Archive.ResultID` 指向 `TighteningResult_Archive` / `PressResult_Archive` / `FluidResult_Archive` 的 `ID`（见第 3.1 节原文说明）。

## 5.3 标识（Identifier）— 源文件第 28 页

### `ResultIdentifier_Archive`

| 列名                           | 数据类型           |
| ---------------------------- | -------------- |
| ResultID                     | bigint         |
| RDT_YYYYMMDD                 | int            |
| Identifier                   | nvarchar(1024) |
| SortOrder                    | int            |
| ResultIdentifierTypeID       | bigint         |
| ResIdentTypeLanguageConstant | nvarchar(255)  |

> 注：原文缩写为 `ResIdentTypeLanguageConstant`（Ident 用大写 I），照录。

### `ResultIdentification_Archive`

| 列名                       | 数据类型             |
| ------------------------ | ---------------- |
| ResultID                 | bigint           |
| RDT_YYYYMMDD             | int              |
| ResultIdentificationCode | uniqueidentifier |
| InsertDateTime           | datetime         |

## 5.4 版本（Version）— 源文件第 28 页

### `ArchiveVersion`

| 列名              | 数据类型     |
| --------------- | -------- |
| MajorLevel      | int      |
| MinorLevel      | int      |
| PatchLevel      | int      |
| CreatedDateTime | datetime |

> 注：原图该列显示为 `CreatedDateTi...`（截断），还原为 `CreatedDateTime`。第 3.2 节正文称此表为 `Version` 表，图面表名为 `ArchiveVersion`，以图面为准。

# 6 SQL Server 与 Oracle 的数据类型映射（Datatype mapping）

| SQL Server       | Oracle        | Note          |
| ---------------- | ------------- | ------------- |
| bigint           | number(19)    |               |
| int              | number(10)    |               |
| smallint         | number(5)     |               |
| bit              | number(1)     |               |
| float            | binary_double |               |
| real             | binary_float  |               |
| datetime         | timestamp(6)  | alt date      |
| uniqueidentifier | char(38)      | alt raw       |
| varchar          | varchar2      | alt nvarchar2 |
| nvarchar         | nvarchar2     |               |
| nvarchar(max)    | nclob         |               |
| image            | blob          |               |

> 原文该表 `Note` 列中，`datetime`、`uniqueidentifier`、`varchar` 三行分别为 `alt date`、`alt raw`、`alt nvarchar2`（"alt" 即可选的替代类型），其余行为空。

---

# 附录 A　表清单总览（97 张）

## A.1 采集库（ACDC 76 张 + TNDC_Legacy 12 张）— 合计 88 张

| #  | 表名                             | 所属图（章节 / 页）                                                     |
| -- | ------------------------------ | --------------------------------------------------------------- |
| 1  | SystemType                     | 4.1 / p10、p16                                                   |
| 2  | UnitChangeLog                  | 4.1 / p10                                                       |
| 3  | Unit                           | 4.1 / p10、p11、p12、p13、p16、p21                                   |
| 4  | UnitToProgram                  | 4.1 / p10、p11、p13                                               |
| 5  | UnitReporting                  | 4.1 / p10                                                       |
| 6  | UnitLink                       | 4.1 / p10                                                       |
| 7  | ToolToUnit                     | 4.1 / p10、p14                                                   |
| 8  | Event                          | 4.1 / p10；4.6 / p16、p17、p18                                     |
| 9  | Result                         | 4.1 / p10；4.3 / p14；4.7 / p19；4.8 / p21；4.8.2 / p23；4.8.4 / p25 |
| 10 | Program                        | 4.1 / p11；4.2 / p13、p21                                         |
| 11 | PowerFocusUnitKeys             | 4.1 / p11                                                       |
| 12 | PowerFocusProgramKeys          | 4.1 / p11                                                       |
| 13 | PowerMacsUnitKeys              | 4.1 / p11                                                       |
| 14 | PowerMacsProgramKeys           | 4.1 / p11                                                       |
| 15 | PF6000UnitKeys                 | 4.1 / p11                                                       |
| 16 | PF6000ProgramKeys              | 4.1 / p11                                                       |
| 17 | OpenProtocolUnitKeys           | 4.1 / p11                                                       |
| 18 | OpenProtocolProgramKeys        | 4.1 / p11                                                       |
| 19 | ExtraInformationType           | 4.1.1 / p12、p17、p20、p22、p23                                     |
| 20 | UnitToUnitExtraInformation     | 4.1.1 / p12                                                     |
| 21 | UnitExtraInformation           | 4.1.1 / p12                                                     |
| 22 | ParameterGrouping              | 4.1.1 / p12、p13、p14、p17、p20、p22、p23                             |
| 23 | ExtraParameterType             | 4.1.1 / p12、p13、p14、p17、p20、p22、p23                             |
| 24 | ExtraParameterTypeLookup       | 4.1.1 / p12、p13、p14、p17、p20、p22、p23                             |
| 25 | ProgramType                    | 4.2 / p13                                                       |
| 26 | ProgramParameterType           | 4.2 / p13                                                       |
| 27 | ProgramParameter               | 4.2 / p13                                                       |
| 28 | ProgramData                    | 4.2 / p13                                                       |
| 29 | ReferenceGraph                 | 4.2 / p13                                                       |
| 30 | PowerFocusProgramVersion       | 4.2 / p13                                                       |
| 31 | PowerMacsProgramVersion        | 4.2 / p13                                                       |
| 32 | ProgramExtraParamTypeLookup    | 4.2 / p13                                                       |
| 33 | PowerFocusProgramParameter     | 4.2 / p13                                                       |
| 34 | PowerFocusProgramParameterType | 4.2 / p13                                                       |
| 35 | Position                       | 4.3 / p14、p21                                                   |
| 36 | ToolType                       | 4.4 / p14                                                       |
| 37 | Tool                           | 4.4 / p14；4.6.2 / p18；4.8.4 / p25                               |
| 38 | ToolData                       | 4.4 / p14                                                       |
| 39 | ResultToTool                   | 4.4 / p14、p25                                                   |
| 40 | ShiftGroupStructure            | 4.5 / p15                                                       |
| 41 | ShiftGroup                     | 4.5 / p15                                                       |
| 42 | ShiftToShiftGroup              | 4.5 / p15                                                       |
| 43 | Shift                          | 4.5 / p15；4.8.4 / p25                                           |
| 44 | EventCode                      | 4.6 / p16                                                       |
| 45 | EventType                      | 4.6 / p16                                                       |
| 46 | EventLevel                     | 4.6 / p16                                                       |
| 47 | EventToEventExtraInformation   | 4.6.1 / p17                                                     |
| 48 | EventExtraInformation          | 4.6.1 / p17                                                     |
| 49 | EventParameterFloat            | 4.6.1 / p17                                                     |
| 50 | EventParameterInt              | 4.6.1 / p17                                                     |
| 51 | EventParameterString           | 4.6.1 / p17                                                     |
| 52 | EventToTool                    | 4.6.2 / p18                                                     |
| 53 | EventToResult                  | 4.6.2 / p18                                                     |
| 54 | UnBoundGraph                   | 4.7 / p19（已标注将废弃）                                               |
| 55 | GraphType                      | 4.7 / p19                                                       |
| 56 | GraphBase                      | 4.7 / p19；4.7.1 / p20；4.8.4 / p25                               |
| 57 | Graph                          | 4.7 / p19、p20                                                   |
| 58 | ResultToGraph                  | 4.7 / p19；4.8.4 / p25                                           |
| 59 | GraphToGraphExtraInformation   | 4.7.1 / p20                                                     |
| 60 | GraphExtraInformation          | 4.7.1 / p20                                                     |
| 61 | MeasurementPoint               | 4.7.1 / p20                                                     |
| 62 | ResultIdentification           | 4.8 / p21                                                       |
| 63 | ResultTightening               | 4.8 / p21                                                       |
| 64 | ResultPress                    | 4.8 / p21                                                       |
| 65 | ResultFluid                    | 4.8 / p21                                                       |
| 66 | ResultOtherData                | 4.8 / p21                                                       |
| 67 | ResultStatusType               | 4.8 / p21                                                       |
| 68 | ResultToResultExtraInformation | 4.8.1 / p22、p23、p25                                             |
| 69 | ResultExtraInformation         | 4.8.1 / p22、p23、p25                                             |
| 70 | ResultValueFloat               | 4.8.1 / p22                                                     |
| 71 | ResultValueInteger             | 4.8.1 / p22                                                     |
| 72 | ResultValueString              | 4.8.1 / p22                                                     |
| 73 | ResultValueType                | 4.8.1 / p22                                                     |
| 74 | ResultStepIndex                | 4.8.2 / p23                                                     |
| 75 | ResultStep                     | 4.8.2 / p23                                                     |
| 76 | ResultStepValueFloat           | 4.8.2 / p23                                                     |
| 77 | ResultStepValueInteger         | 4.8.2 / p23                                                     |
| 78 | ResultStepValueString          | 4.8.2 / p23                                                     |
| 79 | ResultStepValueType            | 4.8.2 / p23                                                     |
| 80 | ResultToReferenceResult        | 4.8.3 / p24                                                     |
| 81 | UnBoundReferenceResult         | 4.8.3 / p24                                                     |
| 82 | ResultToErrorInformation       | 4.8.4 / p25                                                     |
| 83 | ErrorInformation               | 4.8.4 / p25                                                     |
| 84 | ResultToResultIdentifier       | 4.8.4 / p25                                                     |
| 85 | ResultIdentifier               | 4.8.4 / p25                                                     |
| 86 | ResultToJobResult              | 4.8.4 / p25                                                     |
| 87 | JobResult                      | 4.8.4 / p25                                                     |
| 88 | ResultToShift                  | 4.8.4 / p25                                                     |


## A.2 TNDC_Legacy 键表交叉索引 — 8 张（已含于 A.1）

| # | 表名                      | 所属图（章节 / 页） |
| - | ----------------------- | ----------- |
| 1 | PowerFocusUnitKeys      | 4.1 / p11   |
| 2 | PowerFocusProgramKeys   | 4.1 / p11   |
| 3 | PowerMacsUnitKeys       | 4.1 / p11   |
| 4 | PowerMacsProgramKeys    | 4.1 / p11   |
| 5 | PF6000UnitKeys          | 4.1 / p11   |
| 6 | PF6000ProgramKeys       | 4.1 / p11   |
| 7 | OpenProtocolUnitKeys    | 4.1 / p11   |
| 8 | OpenProtocolProgramKeys | 4.1 / p11   |

> 说明：A.2 是本附录的**交叉索引**，这 8 张表已计入 A.1（编号 11–18），不重复统计。  
> `PowerFocusProgramVersion`、`PowerMacsProgramVersion`、`PowerFocusProgramParameter`、`PowerFocusProgramParameterType` 在 p13 图面上同样带 `(TNDC_Legacy)` 后缀，已计入 A.1 的编号 30、31、33、34。因此 `TNDC_Legacy` 模式下共 **12** 张，`ACDC` 模式下共 **76** 张，采集库合计 **88** 张；再加归档库 **9** 张，全文共 **97** 张表。

## A.3 归档库 — 9 张

| # | 表名                           | 所属图（章节 / 页）       |
| - | ---------------------------- | ----------------- |
| 1 | ArchiveSearchLookup          | 5.1 / p26         |
| 2 | TighteningResult_Archive     | 5.1 / p26、p27、p28 |
| 3 | PressResult_Archive          | 5.1 / p26、p27、p28 |
| 4 | FluidResult_Archive          | 5.1 / p26、p27、p28 |
| 5 | GraphBase_Archive            | 5.2 / p27         |
| 6 | Graph_Archive                | 5.2 / p27         |
| 7 | ResultIdentifier_Archive     | 5.3 / p28         |
| 8 | ResultIdentification_Archive | 5.3 / p28         |
| 9 | ArchiveVersion               | 5.4 / p28         |

---

# 附录 B　表间关系（原图连线 + 列级推断）

## B.1 原图连线（事实）

原图用连线表示主表—从表方向（主表端为钥匙、从表端为分叉），**连线只落在表框上，不指向具体列**。按第 4、5 章逐页转录，主干关系如下：

- **单元域**：`SystemType`→`Unit`；`Unit`→`UnitChangeLog`、`UnitToProgram`、`UnitReporting`、`UnitLink`、`ToolToUnit`、`Event`、`Result`、`UnitToUnitExtraInformation`；`Unit`↔ 各 `*UnitKeys`。
- **程序域**：`Unit`→`UnitToProgram`→`Program`；`Program`→`ProgramType`、`ProgramParameter`、`ProgramData`、`ReferenceGraph`；`ProgramParameterType`→`ProgramParameter`；`*UnitKeys`→`*ProgramKeys`；`PowerFocusProgramParameter`→`PowerFocusProgramParameterType`。
- **附加参数域**：`ParameterGrouping`→`ExtraParameterType`→`ExtraParameterTypeLookup`；`ExtraInformationType` 连接到各 `*To*ExtraInformation` 连接表。
- **位置/工具域**：`Position`→`Result`；`ToolType`→`Tool`；`Tool`→`ToolData`、`ResultToTool`、`ToolToUnit`。
- **班次域**：`ShiftGroup`↔`ShiftGroupStructure`；`ShiftToShiftGroup` 连接 `Shift` 与 `ShiftGroup`。
- **事件域**：`Event`→`EventCode`；`SystemType`/`EventType`/`EventLevel`→`EventCode`；`Event`→`EventParameterInt/Float/String`、`EventToEventExtraInformation`→`EventExtraInformation`、`EventToTool`→`Tool`、`EventToResult`→`Result`。
- **曲线域**：`GraphType`→`GraphBase`、`Graph`；`Result`→`ResultToGraph`→`Graph`、`GraphBase`；`Graph`→`MeasurementPoint`；`GraphBase`→`GraphToGraphExtraInformation`→`GraphExtraInformation`。
- **结果域**：`Result`→`ResultTightening`/`ResultPress`/`ResultFluid`/`ResultOtherData`/`ResultIdentification`；各子表状态列→`ResultStatusType`；`Result`→`ResultValueFloat/Integer/String`→`ResultValueType`；`Result`→`ResultStep`→`ResultStepValueFloat/Integer/String`→`ResultStepValueType`；`Result`→`ResultToReferenceResult`、`UnBoundReferenceResult`、`ResultToErrorInformation`→`ErrorInformation`、`ResultToResultIdentifier`→`ResultIdentifier`、`ResultToJobResult`→`JobResult`、`ResultToShift`→`Shift`。

## B.2 列级外键（按命名约定推断，非原文标注）

规则：`XxxID` → 表 `Xxx` 的主键 `ID`；连接表（`XxxToYyy`）两端各指向对应表主键。按此可完整还原列级关系，例如：

| 从（列）                                                                                                        | 到（表.列）                                                                                         |
| ----------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| `Result.UnitID` / `ProgramID` / `PositionID` / `JobResultID` / `ResultStatusTypeID`                         | `Unit.ID` / `Program.ID` / `Position.ID` / `JobResult.ID` / `ResultStatusType.ID`              |
| `ResultTightening` / `ResultPress` / `ResultFluid` / `ResultOtherData` 的 `ResultID`                         | `Result.ID`（1:1）                                                                               |
| `ResultTightening.FinalAngleStatusID` 等 `*StatusID` / `*StatusTypeID`                                       | `ResultStatusType.ID`                                                                          |
| `Tool.TypeID`→`ToolType`、`Event.EventCodeID`→`EventCode`、`EventCode.SystemTypeID`→`SystemType`              | 同左                                                                                             |
| `ToolToUnit.ToolID/UnitID`、`ResultToTool.ResultID/ToolID`、`EventToTool.EventID/ToolID`                      | 对应主表 `ID`                                                                                      |
| `ShiftToShiftGroup.ShiftID` / `ShiftGroupID`、`ShiftGroupStructure.ParentShiftGroupID` / `ChildShiftGroupID` | `Shift.ID` / `ShiftGroup.ID`（自关联同为 `ShiftGroup.ID`）                                            |
| `UnitToProgram.UnitID/ProgramID`、`UnitToUnitExtraInformation.*`                                             | `Unit.ID` / `Program.ID` / `ExtraInformationType.ID` / `UnitExtraInformation.ID`               |
| `ResultValue*.ResultValueTypeID`、`ResultStepValue*.ResultStepValueTypeID`                                   | `ResultValueType.ID` / `ResultStepValueType.ID`                                                |
| `GraphBase_Archive.ResultID`                                                                                | `TighteningResult_Archive.ID` / `PressResult_Archive.ID` / `FluidResult_Archive.ID`（三选一，见 3.1） |

> 该推断与第 2 章正文描述一致，但**未经数据库实物校验**；用它生成 DDL 前应先在目标库核对约束。

---

# 附录 C　正文与图面不一致处（原文自身差异，均照录未改）

| 位置          | 正文表述                             | 图面实际                                                                                                |
| ----------- | -------------------------------- | --------------------------------------------------------------------------------------------------- |
| 2.2.2       | 提到表 `ProgramToMasterProgram`     | 第 4 章各图中**未出现**该表                                                                                   |
| 2.6         | 称额外信息存于 `ToolExtraInformation` 表 | 图中表名为 `ToolData`（`ToolID` + `ToolInformation`）                                                      |
| 2.7         | 写作 `GraphExtrainformation`       | 图中为 `GraphExtraInformation`                                                                         |
| 2.5.1       | 提到 `ResultValueSortOrder` 用于分组   | 图中无该列；`ResultToResultIdentifier`、`ResultToErrorInformation`、`ResultToShift` 等带 `SortOrder`          |
| 3.2         | 称归档版本表为 `Version`                | 图面表名为 `ArchiveVersion`                                                                              |
| 4.7 / p19   | —                                | 两处 `NOTE!`：`UnBoundGraph` 整表将废弃；`Graph` 中 8 列将废弃（含原文拼写笔误 `SamplteTime`/`AmgleOffset`/`AngleFacrot`） |
| 4.8.4 / p25 | —                                | `ErrorInformation.LanguageCOnstant`（大写 O）、`ResultIdentifier_Archive.ResIdentTypeLanguageConstant`   |

---

# 附录 D　转录方法与可信度说明

| 环节    | 做法                                                                                   |
| ----- | ------------------------------------------------------------------------------------ |
| 页面转图  | 用 PyMuPDF 将 29 页按 200 dpi 渲染为 `pages/page-01.png ~ page-29.png`                      |
| 图表页识别 | 第 10–28 页逐页多模态读图，逐表框抄录表名、列名、数据类型、钥匙（PK）标记                                            |
| 文字页校对 | 第 1–9、29 页正文与表格用 PDF 文字层提取后与页面图核对（文字层对 `IdentifierCheckSum` 等列曾丢类型，已由图面补齐为 `bigint`） |
| 截断还原  | 图面 `...` 截断列名，以同表在其它页的完整显示优先，其次按命名规律还原，均已在表下注明                                       |
| 未做之事  | 未连接实际数据库核对；未生成 DDL；未补写原文没有的注释、约束、索引信息                                                |

> 结论：本文档可作为 ToolsNet 8.13.0（数据库版本 36）SQL Server 采集库与归档库的**结构与字段级参考**。若用于建库或迁移，请以实际数据库 `INFORMATION_SCHEMA` / `sys.columns` 输出为准复核。
