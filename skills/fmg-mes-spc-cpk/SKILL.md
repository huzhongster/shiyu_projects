---
name: fmg-mes-spc-cpk
description: 对扭矩、角度、涂胶量、焊接功率、重量、OCV 压差等连续特性做过程能力分析：算 Cp/Cpk/Pp/Ppk、超差 ppm、画直方图，识别双峰与偏移，并按点位/设备/班次分组比较。当需要判断某工序是否稳定、客户要求提交 Cpk 报告、或解释"限值够不够"时使用。
entry: scripts/spc_cpk.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-spc-cpk/scripts/spc_cpk.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；`analyze --csv ... --col ... --lsl ... --usl ...` 会输出 Cpk/PPM 与直方图。

# 过程能力分析 SPC / CPK / PPM

## 特性 → 数据源映射

| 特性 | 表 | 取值列 | 限值来源 |
|---|---|---|---|
| 拧紧扭矩 N·m | `Pack_BatteryScrew` | `Torque` | 同表 `TorqueMin`/`TorqueMax`（快照）或 `Pack_RouteProcess.ScrewTorqueMin/Max`（配置） |
| 拧紧角度 ° | `Pack_BatteryScrew` | `Angle` | `AngleMin`/`AngleMax` |
| 电动量 | `Pack_BatteryScrew` | `Electric` | `ElectricMin`/`ElectricMax` |
| 涂胶宽度 | `Pack_GlueData` | `GlueWidth` | `Pack_RouteProcessParameter`（`ParamterMapCode`） |
| 涂胶量 | `Pack_GlueData` | `GlueAmountA`/`GlueAmountB`/`GlueVolume` | 同上 |
| 焊接功率 | `Pack_Welding` | `WeldOuterPower`/`WeldInnerPower` | 同上 |
| 气体流量 | `Pack_Welding` | `WeldShieldGasFlow` | 同上 |
| 包重量 kg | `Pack_BatteryWeigh` | `Weight` | 同表无上下限，需人工给定 |
| OCV 压差 mV | `Pack_TestOCV` | `VoltageDropMin`/`VoltageDropMax`、`KMax`/`KMin` | 同表 |
| 模组段任意参数 | `Module_ProcessDataCollection` | `ParamValue` + `LowerLimit`/`UpperLimit`（纵表自带限值，最省事） |

## 两步走

**第一步：从库导出 CSV**（用户在 SSMS 执行，另存 CSV）

```sql
SELECT ScrewBoltNo, Torque, Angle, Electric,
       TorqueMin, TorqueMax, AngleMin, AngleMax, Result
FROM Pack_BatteryScrew
WHERE StationCode = 'OP30'
  AND FinishTime >= '2026-10-01' AND FinishTime < '2026-12-01'
  AND ReworkStatus = 0 AND IsDeleted = 0;
```

**第二步：离线算能力并画图**

```bash
$PY $MES spc --csv torque.csv --col Torque --lsl 30 --usl 40 --target 35
```

输出：n / mean / stdev / min / max / Cp / Cpk / Pp / Ppk / 超差件数 / ppm / 判定 / ASCII 直方图。

## 判定标准（写报告直接用）

| Cpk | 判定 | 处置建议 |
|---|---|---|
| ≥ 1.67 | 优秀 | 可考虑放宽检验频次 |
| 1.33 ~ 1.67 | 合格 | 维持，关注趋势 |
| 1.00 ~ 1.33 | 临界 | 查偏移来源（夹具/来料/温漂），加严监控 |
| < 1.00 | 不足 | 停线评估或 100% 全检，限值与工艺必须改一项 |

Cpk 与 Ppk 差距大（> 0.3）说明**过程有异常波动**（换批、换人、换设备），不是单纯偏移。

## 分组比较（同一天同一设备才算同分布）

```sql
SELECT StationCode, EquipmentCode, ScrewBoltNo,
       COUNT(*) AS n,
       AVG(Torque) AS 均值,
       STDEV(Torque) AS 标准差,
       MIN(Torque) AS 最小, MAX(Torque) AS 最大,
       SUM(CASE WHEN Result = 0 THEN 1 ELSE 0 END) AS NG
FROM Pack_BatteryScrew
WHERE FinishTime >= '2026-10-01' AND IsDeleted = 0 AND ReworkStatus = 0
GROUP BY StationCode, EquipmentCode, ScrewBoltNo
HAVING COUNT(*) >= 30
ORDER BY 标准差 DESC;
```

按 `ScrewBoltNo` 分组是拧紧分析的关键——**同一个点位才有可比性**，把 8 个螺栓混在一起算 Cpk 会得到假的好数字（组间差异被当成过程能力）。

## 双峰识别

直方图出现两个峰，通常是：
1. 两台设备/两把枪混算 → 按 `EquipmentCode` 分开。
2. 两个批次物料混算 → 关联 `Pack_BatteryMaterial.LotNo` 分开。
3. 中途改过配方 → 按时间切开看前后两段均值。

```sql
-- 时间序列看均值漂移（每 2 小时一个点）
SELECT DATEADD(HOUR, DATEDIFF(HOUR, 0, FinishTime) / 2 * 2, 0) AS 时段,
       COUNT(*) AS n, AVG(Torque) AS 均值, MIN(Torque) AS 最小, MAX(Torque) AS 最大
FROM Pack_BatteryScrew
WHERE StationCode = 'OP30' AND FinishTime >= '2026-10-01' AND IsDeleted = 0
GROUP BY DATEADD(HOUR, DATEDIFF(HOUR, 0, FinishTime) / 2 * 2, 0)
ORDER BY 时段;
```

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-spc-cpk/scripts/spc_cpk.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| Cpk 不足 | `analyze` 输出 Cpk < 1.33（< 1.0 视为阻断） | 重要 | 1) 先看分布形态；2) 提工艺改进或加严来料；3) 改进前该参数不纳入放行判据 | 工艺 | 24 小时内 |
| 分布双峰 / 明显非正态 | `analyze` 直方图双峰或偏度异常 | 重要 | 按可疑因子（设备 / 班次 / 供应商）分层重算 Cpk，不要用合并值 | 工艺 | 24 小时内 |
| Cpk 与 Ppk 背离明显 | 两者差 > 0.3 | 提示 | 说明过程不稳定，查特殊原因（换型 / 校准 / 人员） | 工艺 | 记入周报 |
| 样本量不足 | 样本 < 30 | 提示 | 结论标注「推断」，不作为停线或放行依据 | 质量 | 记入周报 |
| 限值与工艺配置不符 | `limits` 与现行工艺卡不一致 | 重要 | 以工艺卡为准；改限值后必须重算全部历史 Cpk | 工艺 + 数据管理员 | 24 小时内 |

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

1. 能力汇总表：特性 / n / 均值 / σ / Cp / Cpk / Ppk / ppm / 判定。
2. 直方图（ASCII 或转成图片）。
3. 若 Cpk < 1.33，给「偏移还是波动」的判断 + 下一步取证 SQL（按设备/批次/时段分组）。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

