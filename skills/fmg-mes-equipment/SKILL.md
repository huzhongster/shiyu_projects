---
name: fmg-mes-equipment
description: 分析包装线设备在线离线与自动手动状态（Pack_EquipmentStatus）、按钮呼叫记录（Pack_ButtonCallRecord）、上位机应用版本发布（SYS_ApplicationRelease），并明确提示报警配置已弃用、报警与呼叫表当前为空。当需要排查设备离线、统计呼叫频次、核对上位机版本一致性，或解释停机/OEE 数据来源时使用。
entry: scripts/equipment.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-equipment/scripts/equipment.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；无 CSV/DB 时用 `sql` 子命令拿可直接执行的 SELECT。

# 设备状态 / 呼叫 / 上位机版本

## 可用表与弃用表

| 表 | 状态 | 说明 |
|---|---|---|
| `Pack_EquipmentStatus` | 可用 | `EquipmentCode`、`EquipmentStatus`、`EquipmentModel`、`IsOutLine`、`OnlineMode`、`IsAuto`、`StationCode`、`Sort`、`IsArea`、`IsCheck`、`IsOutCheck` |
| `Pack_ButtonCallRecord` | **当前 0 行** | `ButtonType`、`CallType`、`ButtonTimes`、`StationCode`、`ButtonId`；空表不是「0 次呼叫」 |
| `SYS_ApplicationRelease` | 可用 | 上位机版本发布：`ApplicationCode`、`VersionNo`、`PackageFileName`、`Sha256`、`DownloadUrl`、`PublishStatus` |
| `Pack_EquipmentAlarmConfig` | **弃用**（表注释明写） | 不要基于它做报警配置 |
| `Pack_EquipmentAlarmLog` | **当前 0 行**（历史注释暂时弃用） | 不要基于它算停机率/MTBF；OEE 已改用工序间隔推断 |

有用户要求「报警统计」时，**必须先说明**：`Pack_EquipmentAlarmConfig` 已弃用，
`Pack_EquipmentAlarmLog` 当前 0 行，`Pack_ButtonCallRecord` 当前也为 0 行；再问是否有
其他报警数据源（PLC/SCADA/设备厂商系统）。不要拿空表硬算出一个数字，也不要把
「表为空」说成「0 次停机」。OEE 的停机口径由 `oee_downtime_summary` 给出，并标注推断。

## 设备在线状态

```sql
SELECT StationCode, EquipmentCode, EquipmentModel,
       EquipmentStatus, IsOutLine, OnlineMode, IsAuto, IsCheck, IsOutCheck
FROM Pack_EquipmentStatus
WHERE IsDeleted = 0
ORDER BY StationCode, Sort;
```

`IsOutLine = 1` 通常表示设备被移出产线（维修/停用）；`OnlineMode` 表示联机/脱机模式。**取值语义先 `SELECT DISTINCT` 确认**，不同项目对 `EquipmentStatus` 的编码定义不同。

```sql
-- 在线率快照
SELECT COUNT(*) AS 设备总数,
       SUM(CASE WHEN IsOutLine = 1 THEN 1 ELSE 0 END) AS 已移出产线,
       SUM(CASE WHEN IsAuto = 1 THEN 1 ELSE 0 END) AS 自动模式,
       SUM(CASE WHEN IsCheck = 1 THEN 1 ELSE 0 END) AS 需点检
FROM Pack_EquipmentStatus WHERE IsDeleted = 0;
```

## 呼叫分析

```sql
SELECT StationCode, ButtonType, CallType, COUNT(*) AS 呼叫次数,
       SUM(ISNULL(ButtonTimes, 0)) AS 累计按键次数,
       MIN(CreateTime) AS 首次, MAX(CreateTime) AS 末次
FROM Pack_ButtonCallRecord
WHERE CreateTime >= DATEADD(DAY, -7, GETDATE())
GROUP BY StationCode, ButtonType, CallType
ORDER BY 呼叫次数 DESC;
```

某工站呼叫次数远高于其他工站 = 该工站缺料频繁或异常处理慢，通常和 `Pack_BatteryMaterialBatch` 的断料时间吻合。关联验证：

```sql
SELECT c.StationCode, CAST(c.CreateTime AS date) AS 日期, COUNT(*) AS 呼叫次数
FROM Pack_ButtonCallRecord c
WHERE c.CreateTime >= DATEADD(DAY, -7, GETDATE())
GROUP BY c.StationCode, CAST(c.CreateTime AS date)
ORDER BY 呼叫次数 DESC;
```

## 上位机版本一致性

```sql
WITH cur AS (
    SELECT ApplicationCode, VersionNo, VersionMajor, VersionMinor, VersionPatch, VersionRevision,
           Platform, ReleaseChannel, PublishStatus, PublishedAt, IsMandatory, MinSupportedVersion,
           ROW_NUMBER() OVER (PARTITION BY ApplicationCode ORDER BY PublishedAt DESC) AS rn
    FROM SYS_ApplicationRelease
    WHERE IsDeleted = 0 AND PublishStatus = 1
)
SELECT * FROM cur WHERE rn = 1 ORDER BY ApplicationCode;
```

`MinSupportedVersion` 用来判断现场旧版本是否必须强制升级；`IsMandatory = 1` 的版本必须全量推。

```sql
-- 校验包完整性用 Sha256，不要只看文件名
SELECT ApplicationCode, VersionNo, PackageFileName, PackageSize, Sha256,
       DownloadUrl, PublishedAt
FROM SYS_ApplicationRelease
WHERE PublishStatus = 1 AND IsDeleted = 0
ORDER BY ApplicationCode, PublishedAt DESC;
```

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-equipment/scripts/equipment.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 离线状态却有数据 | `status` 显示 offline 但之后仍有数据落库 | 重要 | 1) 核对状态表与日志时间；2) 多为状态回写失败，按数据为准并修回写 | IT | 24 小时内 |
| 上位机版本不一致 | 同型号设备出现两个软件版本 | 重要 | 统一版本，否则同一参数口径不同，统计结论不可比 | 设备 | 24 小时内 |
| 心跳长时间中断 | `status` 心跳时间超过 10 分钟 | 重要 | 1) 现场确认设备是否在运行；2) 排查网络与网关；3) 中断期数据按缺失处理 | 设备 + IT | 24 小时内 |
| 呼叫无人响应 | `calls --days` 平均响应超过约定 SLA | 重要 | 调整排班或叫料机制，并把超时呼叫纳入班组考核 | 生产 | 24 小时内 |
| 已弃用报警表仍有写入 | `status` 命中弃用表名 | 提示 | 确认切流是否完成，未完成则补齐切换 | IT | 记入周报 |

### 处置原则

1) **先定性**：对照上表确认级别，定不了级的按高一级处理（宁可多停一次）。
2) **再止损**：阻断级先停线 / 停发货并留证（截图 + 导出 CSV + 记住时间窗），再查原因；重要级先隔离问题批次，不影响其他工单。
3) **后固化**：24 小时内补齐「时间窗 / 涉及编码 / 判定依据 / 处置结论 / 责任人」五要素，回填异常台账，并把触发条件补进本技能的检查项，防止复发。

### 脚本失败怎么办

> 本表所有技能通用：脚本跑不动属于**工具问题**，不要当成数据问题下结论。

| 现象 | 退出码 | 判定 | 处置 |
|---|---|---|---|
| `无法连接数据库：pyodbc/pymssql 均不可用` | — | 环境缺驱动（**不是数据问题**） | `pip install -r requirements.txt`；再用 `curl '/health?deep=1'` 确认 `db.probe.ok=true` 后重跑，缺驱动时不要下任何数据结论 |
| 结果里出现 `MOCK-CODE-*` / 数值整齐等差 | 0 | 连到了 mock 库（`tools/sqlserver_mirror.py` 合成的假数据） | 只能验证链路与口径，**禁止**当过程能力/结论汇报；换真实 MES 数据源或导出真 CSV 重跑 |
| `错误：…未找到列` / 提示实际列名 | 2 | CSV 列名与预期不符 | 按提示里的真实列名重传 `--col` / `--by`；或改用 `sql` 子命令导出标准列 |
| `错误：文件不存在 / 无法读取 / 编码错误` | 2 | 路径写错，或 CSV 是 GBK 编码 | 路径加引号重试；Excel 另存为「CSV UTF-8」后重跑 |
| `错误：字典中不存在表 X` | 2 | 表名写错，或用了已弃用表 | `python skills/fmg-mes-dict/scripts/mes.py search 关键词` 查正确表名 |
| 输出 `（无数据）` / 0 行 | 0 | 时间窗内无数据，或筛选条件过严 | 先放宽时间窗跑通链路，确认有数据后再逐步收窄条件 |
| 输出全 0 / 全 `-` | 0 | 该列数据源根本没采集（不是真的 0） | 按「数据缺失」条目处置：查采集点、联系设备/IT，禁止直接当 0 值出结论 |
| `技能执行超时` | timeout | 样本量过大 | 先用 `sql` 子命令加 `TOP 1000` 抽样定位问题，再按天/按班次分批跑 |
| `技能以 1 退出` 且带 Traceback | 1 | 脚本 bug 或非预期数据格式 | 保留 stderr 原文，改用 `sql` 子命令拿 SQL 手工执行取结论，并上报 IT |

> 拿不准就先空参数跑一次本脚本，看「## 子命令」里有哪些能力。

## 环境与铁律

字典资产：`skills/fmg-mes-dict/assets/data_dict.json`（153 表 / 2862 字段，由 `tools/build_data_dict_from_db.py` 从线上库元数据生成；历史 HTML 字典为 92 表 / 1869 字段）。

```bash
PY=python3
MES=skills/fmg-mes-dict/scripts/mes.py

$PY $MES search 扭矩        # 先定位表和字段，禁止臆造列名
$PY $MES table Pack_BatteryScrew
$PY $MES cols Pack_BatteryScrew --no-audit
```

1. **列名必须来自字典**：拼任何 SQL 前先 `cols <表>` 核对；字典查不到就明说查不到，不要猜。
2. **过滤口径**：业务表统一 `IsDeleted = 0`；查询必须带时间范围；日志表（`LOG_*`、`Module_Mes*Log`、`mes_upload_log_mes_log`）没有 `IsDeleted` 列，不要硬加。
3. **SQL Server 方言**：标识符 `[col]`，字符串 `N''`，分页用 `OFFSET/FETCH`，取前 N 行用 `TOP`。
4. **不假设能连库**：默认交付「可直接执行的 SQL + 结论模板」；若用户给了 CSV 导出，用 `$PY $MES spc/oee` 做离线统计。
5. **枚举值以列注释为准**：本库大量列是整型状态码（如 `PackStatus 0:生产中 1:完成下线 2:NG 3:返修上线`），注释里写了就用注释，没写就说"语义待确认"。

## 交付

1. 设备状态快照表（工站 / 设备 / 在线 / 自动 / 移出）。
2. 呼叫热度表 + 与断料/异常的时间关联（若有）。
3. 上位机版本一致性清单（含必须强升的版本）。
4. 明确写出「报警类指标因源表为空/弃用而无法计算；OEE 停机来源是 MES 还是推断」。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

