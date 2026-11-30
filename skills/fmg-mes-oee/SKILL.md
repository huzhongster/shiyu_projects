---
name: fmg-mes-oee
description: 基于工序生命周期与过站数据计算工站节拍（均值/中位/P95）、识别瓶颈工站，并给出 OEE 三要素、六大损失、30 天 P5 理想节拍与产能换算。当需要回答产线能不能达成计划产量、瓶颈在哪、OEE 为什么高/低、停线损失多少时使用。
entry: scripts/oee.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-oee/scripts/oee.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；无 CSV/DB 时用 `sql` 子命令拿可直接执行的 SELECT。

# 节拍 / 瓶颈 / OEE 分析

## 数据基础

| 指标 | 数据来源 | 列 |
|---|---|---|
| 实际节拍 CT | `Pack_RouteProcessLifeCycle` | `CycleSeconds`（工步级，取 `StepLevel=0`） |
| 单件在站时长 | `Pack_StationCrossInfo` | `InBoundTime` → `OutBoundTime` |
| 产出计数 | `Pack_RouteProcessLifeCycle` | 当前 OEE 服务按工序完成条数计；`Pack_BatteryPackInfo.PackStatus=1` 可作下线数对照 |
| 设备在线/离线 | `Pack_EquipmentStatus` | `EquipmentStatus`、`IsOutLine`、`OnlineMode`、`IsAuto` |
| 停机事件 | `Pack_EquipmentAlarmLog` | 当前真实库 **0 行**；OEE 自动降级为工序间隔推断，不能当报警事件 |

> 重要：`Pack_EquipmentAlarmConfig` 已弃用；`Pack_EquipmentAlarmLog` 当前真实库为
> 0 行。**不要再据此断言「OEE 算不出来」** —— 服务层已用工序间隔推断停机，
> 并用 30 天 P5 整包循环作为理想节拍。

## 当前 OEE 服务口径（优先于本技能脚本）

| 要素 | 当前数据源 | 说明 |
|---|---|---|
| 可用率 | `Pack_RouteProcessLifeCycle` 工序间隔 + 日历时间 | 报警表为空时降级为推断，标注「推断，非报警事件」 |
| 性能率 | 工序完成条数 × 近 30 天整包循环 P5 / 运行秒数 | 样本不足回退配置节拍；原始值 >100% 会截断 |
| 质量率 | 业务表末次判定（拧紧/涂胶/视觉/EOL 等） | `Result=2` 表示「完成」，不是 NG |

工具：`oee_readiness` / `oee_loss_tree` / `oee_downtime_summary`。
页面：`#/realtimedata`。接口：`GET /api/oee/readiness` 等。
本技能脚本仍可用于离线 CSV 节拍/瓶颈分析；**完整 OEE 以服务层为准**。

## 节拍分析

```bash
$PY $MES oee --csv lifecycle.csv --station-col StationCode --ct-col CycleSeconds --result-col Result
```

导出 CSV 的 SQL：

```sql
SELECT StationCode, CycleSeconds, Result, StartTime
FROM Pack_RouteProcessLifeCycle
WHERE StartTime >= '2026-10-01' AND StartTime < '2026-12-01'
  AND StepLevel = 0 AND IsDeleted = 0;
```

## 瓶颈判定（不只看平均节拍）

```sql
WITH ct AS (
    SELECT StationCode,
           COUNT(*) AS 件数,
           AVG(CycleSeconds) AS 平均CT,
           MAX(CycleSeconds) AS 最大CT
    FROM Pack_RouteProcessLifeCycle
    WHERE StartTime >= '2026-10-01' AND StartTime < '2026-12-01'
      AND StepLevel = 0 AND Result = 1 AND IsDeleted = 0
    GROUP BY StationCode
),
st AS (   -- 并联工位数（同工序多台并行）
    SELECT ProcessCode, COUNT(DISTINCT StationCode) AS 并联数
    FROM Pack_StationParam GROUP BY ProcessCode
)
SELECT ct.StationCode, ct.件数, ct.平均CT, ct.最大CT
FROM ct ORDER BY ct.平均CT DESC;
```

**有效节拍 = 平均CT / 并联工位数**。两台并行的 OP30 各 40s，有效节拍 20s，不是瓶颈。

## 产能换算

```
日产能 = 班次时长 × 班次数量 × 可用率 × 性能开动率 / 瓶颈有效节拍
```

其中：
- 可用率 = 实际运行时长 / 计划时长。计划时长扣掉计划停机（保养、换型）。
- 性能开动率 = 理论节拍 / 实际节拍。
- 良率 = 一次合格率（见 `fmg-mes-test-quality`）。

```sql
-- 每日实际产出与理论产出对比
SELECT CAST(EndTime AS date) AS 日期,
       COUNT(*) AS 下线包数,
       MIN(EndTime) AS 首包, MAX(EndTime) AS 末包,
       DATEDIFF(MINUTE, MIN(EndTime), MAX(EndTime)) AS 跨度分钟,
       CAST(COUNT(*) * 1.0 / NULLIF(DATEDIFF(MINUTE, MIN(EndTime), MAX(EndTime)), 0) AS decimal(6,3)) AS 实际UPH
FROM Pack_BatteryPackInfo
WHERE PackStatus = 1 AND EndTime >= '2026-10-01' AND IsDeleted = 0
GROUP BY CAST(EndTime AS date)
ORDER BY 日期;
```

用首末包跨度算 UPH 会**低估**（未扣中间停机），只能做趋势不能做考核。

## 设备状态时长（可用率近似）

```sql
SELECT EquipmentCode, EquipmentStatus, IsOutLine, OnlineMode, IsAuto, COUNT(*) AS 变更次数,
       MIN(CreateTime) AS 首次, MAX(CreateTime) AS 末次
FROM Pack_EquipmentStatus
WHERE CreateTime >= '2026-10-01' AND IsDeleted = 0
GROUP BY EquipmentCode, EquipmentStatus, IsOutLine, OnlineMode, IsAuto
ORDER BY EquipmentCode, 变更次数 DESC;
```

`Pack_EquipmentStatus` 是**当前状态快照 + 变更表**的混合体，不是纯事件流水。若要算时长，需要按 `EquipmentCode` 取相邻两条记录的 `CreateTime` 差值，且无法复原历史（早于最早记录的时段不可知）。**这一点必须写进报告的假设里**。

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-oee/scripts/oee.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 节拍为 0 或负数 | `ct` 出现 0 / 负值 | 重要 | 1) 该站节拍整体剔除，不计入瓶颈判断；2) 查时钟与状态表配对 | IT | 24 小时内 |
| P95 与均值背离 | `bottleneck` 中 P95 远高于均值 | 重要 | 以 P95 定瓶颈并据此排产，均值只用于趋势 | 工艺 | 24 小时内 |
| 瓶颈不唯一（两站接近） | `bottleneck` 前两名差距小于 3% | 提示 | 记录并观察，按波动情况轮流优化，不要只盯一个站 | 工艺 | 记入周报 |
| 状态时长溢出（单条超过 24 小时） | `availability` 命中超长状态 | 提示 | 多为忘关状态导致的脏数据，清理后重算 OEE | 数据管理员 | 记入周报 |
| UPH 与 CT 不匹配 | `uph` 结果与理论 3600/CT 偏差超过 10% | 提示 | 核对口径是否含换型 / 停机，再判断是否需要改进 | 工艺 | 记入周报 |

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

1. 工站节拍表（含 P95，P95 才反映实际排队）。
2. 瓶颈工站 + 有效节拍 + 日产能上限。
3. 与计划产量对比的缺口与来源拆分（可用率/性能/良率，三段拆）。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

