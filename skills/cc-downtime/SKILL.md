---
name: cc-downtime
description: 计算长城压铸车间的停机事件、停机时长结构、MTBF/MTTR 与停机造成的产能影响；当问题涉及「设备停了多久 / 停了几次 / 为什么停 / 六大损失 / MTBF / 可用率的分母 / 停机损失多少件」时使用。当前时序库只接入了循环时间 PW_T_CYC（208,527 行、2026-08-01 单日），没有 equipment_status 状态流，因此全部结论都是「由长读数推断」的推断值，置信度 low，必须标注；不适用于需要精确停机时刻、停机原因代码、故障维修工单的场景（那需要补采清单第 59/60/68 项）。
license: MIT
compatibility: 需要只读访问 InfluxDB 2.x（CC_INFLUXDB_TOKEN 或 conf/ts_sink.json）与本地 conf/dict JSON；Python 3.9+，仅标准库；单机单日数据，跨天/周月趋势无数据支撑。
allowed-tools: Read Bash
metadata:
  domain: changcheng-diecast
  language: zh-CN
  scripts: downtime_events, downtime_breakdown, downtime_mtbf, downtime_impact
  depends: cc-cycle-time, cc-data-gap
---

# cc-downtime — 停机与六大损失

## 这个技能解决什么问题

OEE 的第一个要素是可用率，可用率的分母里必须有"停机时间"。而**这个车间现在没有停机数据**：
时序库里不存在 `equipment_status` measurement（不是 0 行，是这张表根本没建），也没有
`equipment_alarm`。所以任何"设备停机了 34 分钟"的说法，目前只能是**推断**。

本技能做三件事：

1. 用循环时间 `PW_T_CYC` 的**长读数**反推停机事件（读数远大于中位循环时间 ⇒ 那段时间机器没在出件）；
2. 把停机按**时长**分档（长停 / 中停 / 短停 / 瞬时），算 MTBF/MTTR，并折算成损失模次；
3. 把"能算"和"算不出"的边界写死在输出里——六大损失里有 4 项连量都算不出，输出里会明确写 `—` 和原因。

**双源契约**：`--source` 只有两个合法值。`inferred`（当前唯一可用）与 `mes`（状态流接通后可用）。
两者走同一套输出结构，MES 一上线把配置里的源偏好改成 `mes` 即可，**不需要改代码**。

## 目录结构

```
cc-downtime/
├── SKILL.md
├── references/
│   └── downtime.md            # 双源契约、推断口径推导、四个坑、实测数字
└── scripts/
    ├── _downtime.py           # 内核：事件、分档、班次拆分、MTBF、损失树（被其余 4 个复用）
    ├── downtime_events.py     # 事件清单 / 数据源状态
    ├── downtime_breakdown.py  # 按档位 / 班次 / 小时 / 六大损失结构
    ├── downtime_mtbf.py       # MTBF / MTTR
    └── downtime_impact.py     # 损失模次折算
```

## 参考文档（证据层）

`references/_index.md` 列出本技能的 3 份文档；`references/downtime.md` 是原有的双源契约文档。
三份原文都是**线下已有的真实记录**，不是需求文档：

| 文档 | 内容 | 已验证数字 |
| --- | --- | --- |
| `停机报表-11号压铸机-2026年8-9月.md` | MES 停机明细，17 列 | 35 笔、合计 **1,950 min**、停机分类 **100% 模具**、烫模合计 **104 件**（27 笔非零：4件×23 / 3件×2 / 5件×1 / 1件×1）、单笔最长 **210 min**（2026-08-17 清粘铝·分流锥粘铝） |
| `11号机设备维修记录.md` | 设备维修工单 | 131 张工单、85 个字段、累计 **10,755 min** |
| `11号机模具维修记录.md` | 模具异常处理 | 24 条、**1,154 min** |

停机报表可直接用于交叉验证（下列分布是逐行数出来的，不是估的）：

- 模具：`MJ-549-01` **32 笔**、`MJ-548-01` 2 笔、`MJ-549-02` 1 笔；
- 班次：白班 19 / 夜班 16；
- 主机手：滕立栓 14 / 李腾飞 11 / 周广灿 8 / 李杭杰 1 / 王赟 1；
- 异常描述：模具异常 28 / 产品多肉 2 / 调整模具 2 / 顶杆印深 1 / 产品缺肉 1 / 清粘铝 1；
- 首件号：8 条有效、7 条填 `未生产` 占位、20 条空白（**77% 无法使用**）；
- 首件号编码：`YYMMDD` + `XA`（白班）/`ZA`（夜班）+ 流水号，如 `260911XA02901549`；
  8 条里 **1 条日期对不上**（`260927ZA13701` 记在 2026-08-27，月份疑似敲错），
  且流水号有两种长度（13 位 / 16 位）。

四条硬约束：

1. **`sources/` 不许改**（手改会被 `--check` 判 `LOCAL_EDIT`）。
2. **报表是 MES 导出，不是 TSDB**。报表的 1,950 min 与本技能从时序库推的停机时长
   **本来就不会相等**（统计口径、区间、阈值均不同）；必须并列呈现两个数并标明来源，
   不许把一个说成另一个的"准确值"。
3. **书面记录不能补时序空白**：报表只覆盖 11# 机、周期 8–9 月；用它证"其他设备没停机"是错的。
4. **主机手/首件号可引用但不可当唯一权威**：5 人里 3 人占 33/35 笔，
   任何"按人统计"的结论必须带样本量声明。

脚本只依赖 `skills/_shared` 的公共模块与 `cc-cycle-time` 的循环内核，**不复制任何计算逻辑**——
停机口径必须和 `cc-cycle-time` 逐字节一致，否则同一份数据会出现两个停机总时长。

## 工作流

### 步骤 1：先确认数据源到底是什么

```bash
cd skills/cc-downtime
python3 scripts/downtime_events.py --source-status
```

输出会直接告诉你 `mes` 可用还是不可用、以及**为什么不可用**。不要跳过这一步：
如果 `mes` 显示可用而你仍用默认的 `inferred`，你就在用推断值冒充实测值。

### 步骤 2：拉事件清单

```bash
python3 scripts/downtime_events.py --fmt table
python3 scripts/downtime_events.py --min-idle 300            # 只看 ≥5 min 的停
python3 scripts/downtime_events.py --start 2026-08-01T00:00:00+08:00 \
                                    --stop  2026-08-02T00:00:00+08:00 --fmt json
```

每行给出：读数、停机秒数、分档、**相对中位循环时间的倍数**、所在班次、原因（当前恒为空）、
置信度、数据源。倍数那一列是自查用的——70× 的读数一眼就知道是真停机。

### 步骤 3：看结构，不要只看总数

```bash
python3 scripts/downtime_breakdown.py                # 三张表一起出
python3 scripts/downtime_breakdown.py --by hour
python3 scripts/downtime_breakdown.py --loss-tree    # 六大损失：哪几项能算
```

跨 08:00 / 20:00 边界的停机**按重叠时长比例拆到两个班次**，不会被整段算给开工的那一班。

### 步骤 4：MTBF / MTTR

```bash
python3 scripts/downtime_mtbf.py --fmt table
python3 scripts/downtime_mtbf.py --min-bucket long
```

只统计 `--min-bucket` 及更长的档位（默认 `mid` = ≥5 min）。把 <1 min 的停算进 MTBF
只会让指标虚高——推断层对秒级停机没有分辨力。

### 步骤 5：折算影响时先说清口径

```bash
python3 scripts/downtime_impact.py                  # 基准 = 实测中位循环时间 → 产能上限损失
python3 scripts/downtime_impact.py --takt 95        # 基准 = 理论节拍 → 相对节拍的产量损失
```

两种基准的结论**不能混用**：前者是"这段时间最多能做多少件"，后者才是"相对标准少做了多少件"。
真正的产量损失需要产量计数（采集清单第 58 项），当前没有。

## 4 个必须先绕开的坑

1. **必须先合并连续相同读数，再切长读数。** 采集侧一次停机可能连写 3~5 个相同读数；
   直接切会把一次停数成 3~5 次，总时长翻倍（48 条长读数 → 23 次事件，31,916 s → 14,777 s）。
   本技能复用 `cc-cycle-time` 的判定顺序，不允许在别处另写一套。
2. **不能用"没读数"当停机。** 采集侧本身就有断档（数据只覆盖 14.19 h / 24 h），
   把断档算成停机会把可用率压到毫无意义的水平。本技能只认"有读数但读数很大"。
3. **分档 ≠ 归因。** "长停 ≥30 min"是时长口径，不是"故障停机"。没有停机原因码
   （清单第 60 项）之前，任何"故障占 58%"的说法都是假的。
4. **班次边界必须按比例拆。** 直接把整段停机记给开始时刻所在班次，会让夜班系统性低估
   （20:00 开工、停到 21:00 的那次停，实际两个班各占一半）。

## 当前客观事实（2026-08-01 实测）

| 项 | 实测值 |
|---|---|
| 循环点位 | `SP-YZ-JQ0443` / `PW_T_CYC`，1,597 行，中位 94.39 s（裁冻结后） |
| 推断停机 | **23 次，14,777 s = 4.10 h**（窗口 14.19 h） |
| 分档 | 长停 2 次 143 min ／ 中停 6 次 63 min ／ 短停 13 次 39 min ／ 瞬时 2 次 2 min |
| 班次 | 白班 18 次 122.9 min ／ 夜班 5 次 123.4 min（跨班次事件 0 次） |
| MTBF / MTTR | 1.34 h / 25.7 min（档位 ≥5 min，8 次） |
| 折算产能损失 | 157 模次（基准 = 中位循环 94.39 s） |
| 可用率代理 | 1 − 4.10 h ÷ 14.19 h = **71.1 %**（`cc-cycle-time` 的 `availability_proxy` 口径） |
| 数据源 | `inferred`，`equipment_status` / `equipment_alarm` 均 **measurement 不存在** |
| KPI 状态 | `downtime.total` partial/proxy；`downtime.mtbf` / `mttr` / `reason` / `changeover` **blocked** |

## 红线

- **不许说"设备停机了 N 分钟"**，只能说"由循环读数推断，该时段有 N 分钟的读数异常长"。
- **不许给停机贴原因**（故障/换模/待料……），原因字段一律 `未归因`。
- **不许把推断停机直接喂进 OEE 整值**：OEE 整值由 `cc_kpi` 的整值门禁统一裁决，当前恒为 False。
- **不许把 MTBF/MTTR 当承诺值报给客户**：分子分母同源，漏报一次停机两者同时失真。
- `--source mes` 而状态流不可用时，必须保留输出里的"已回落"警告，不能静默降级。

## 与其它技能的关系

| 技能 | 关系 |
|---|---|
| `cc-cycle-time` | 上游。本技能复用它的 `load` / `stop_events` / `availability_proxy`，数字必须一致 |
| `cc-data-gap` | 缺口来源。停机相关的缺口项：#59 状态流、#60 原因码、#61 换模时间、#68 故障代码 |
| `cc-oee` | 下游。OEE 的可用率与六大损失树由本技能提供，且必须继承本技能的 `confidence=low` |
| `cc-shift-analysis` | 交叉验证。班次维度的停机分布可与班次循环时间差异互相印证 |
| `cc-rca` | 只有当 MES 状态流接通后，停机事件才能进入根因链的 L1 |

## 环境变量

| 变量 | 用途 |
|---|---|
| `CC_INFLUXDB_TOKEN` | InfluxDB 2.x 只读 token（不给则读 `conf/ts_sink.json`） |
| `CC_PROJECT_ROOT` | 覆盖项目根目录（默认从脚本位置向上推） |
