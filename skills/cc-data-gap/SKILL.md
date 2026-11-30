---
name: cc-data-gap
description: 长城汽车压铸产线的"数据缺口"技能：把 83 项数据采集清单、时序库实测行数、上层 KPI 需求三者对齐，回答"我想算某个指标，还差哪些采集项"。当有人问现在能不能出 OEE、为什么没有真实可用率、为什么 CPK 只能用代理、要补哪些点位才能解锁某个能力、或者要给出补采优先级排期时使用。输出 采集项 × 优先级 × 状态 × 实测证据 × 阻塞了哪些 KPI 的总表，以及按 KPI 反查的解锁清单（P0 先补）。核心是 manifest（人工判定层）+ data_availability（实测层）+ KPI 注册表 三层解耦：行数变了只需重跑一次探测，结论自动跟着变，不改代码。不适用：具体指标的计算（用 cc-cycle-time / cc-spc / cc-oee）、点位语义查询（用 cc-point-catalog）、数据质量不变量（用 cc-data-quality）。
license: MIT
compatibility: 离线可用（只读 conf/*.json 与 dict/*.json，无需数据库）。仅 availability_probe.py 需要环境变量 CC_INFLUXDB_TOKEN（或 conf/ts_sink.json 里的 token）与 influxdb-client 1.36+；MySQL 段可选，缺 core 依赖时自动降级为 not_probed 且不报错。Python 3.9+，全部只读，不写时序库。
allowed-tools: Read Bash
metadata:
  domain: changcheng-diecast
  language: zh-CN
  scripts: gap_report, gap_for_kpi, availability_probe, manifest_lint
  depends: cc-point-catalog, cc-data-quality
---

# 数据缺口（采集清单 × 实测 × KPI）

## 这个技能解决什么问题

回答一个问题，**只回答这一个问题**：**想算某个数，还差什么？**

1. 全厂还有多少数据没采上来？优先级怎么排？（`gap_report.py`）
2. 我关心 OEE / CPK / MTBF，具体卡在哪几项采集上？（`gap_for_kpi.py`）
3. 库里现在到底有多少行、哪些表是空的？（`availability_probe.py`）
4. 这份人工维护的清单有没有写错？（`manifest_lint.py`）

它**不做**任何指标计算。指标怎么算在各自的技能里；这里只保证"能不能算"这件事
说得清楚、说得诚实、而且**数据补齐之后零代码切换**。

## 目录结构

```
cc-data-gap/
├── SKILL.md
├── references/
│   ├── collection_manifest.md      # 83 项清单的可读版 + 状态口径 + 分级规则
│   └── integration_contracts.md    # 10 路系统对接，每路要交出哪些字段
└── scripts/
    ├── _gap.py                     # 公共库：缺口行、KPI 反查、最堵路排序、汇总
    ├── gap_report.py               # 缺口总表（按优先级/分类/状态）
    ├── gap_for_kpi.py              # 按 KPI 反查：缺什么、怎么补、先补哪个
    ├── availability_probe.py       # 唯一连库脚本：刷新实测层快照
    └── manifest_lint.py            # 清单结构自检（CI 门禁用）
```

## 参考文档（证据层）

`references/_index.md` 列出本技能的 4 份文档；`references/collection_manifest.md` 与
`integration_contracts.md` 是原有的三层结构与对接契约文档。

文档在本技能里的作用只有一个，但很关键：**把"缺口"从"不存在"拆成"线下有、未数字化"**。

| 缺口类别 | 文档证据 | 可回收程度 |
| --- | --- | --- |
| 停机/故障时长 | 停机报表 35 笔 1,950 min；设备维修 131 单 10,755 min；模具维修 24 条 1,154 min | **已存在纸质/Excel 记录，只差数字化**（对应采集清单第 59/60 项） |
| 班次/人员/首件追溯 | 停机报表的 `班次` / `主机手` / `首件号` 三列 | **部分可得**（首件号 77% 空白）→ 第 68 项 |
| 模具与设备的对应关系 | `09-设备工装清单` + 报表 `模具` 列 | 可得，但需建立模具台账 |
| 质量判定结果（OK/NG） | 仅供应商报告与 8D，无产线逐件判定 | **不存在**，不是"未数字化" |

四条硬约束：

1. **`sources/` 不许改**（手改会被 `--check` 判 `LOCAL_EDIT`）。
2. **"线下有记录"必须能指向具体文件+字段**：不能笼统说"纸质记录应该存在"；
   没有指向就仍然算"不可得"。
3. **不得因为文档存在就下调缺口等级**：文档只是证明了可回收性，采集清单状态
   （`status`）不改。
4. **不得把文档当数据源**：本技能不解析这些文档做统计，只做“可回收性”引用。

## 三层结构（先理解这个，再看脚本）

| 层 | 文件 | 谁维护 | 变不变 |
|---|---|---|---|
| **人工判定层** | `conf/cc_collection_manifest.json` | 人 | 数据接入时改 `status`/`map` |
| **实测层** | `conf/cc_data_availability.json` | `availability_probe.py` | 重跑即更新 |
| **KPI 需求层** | `skills/_shared/cc_kpi`（模块） | 人 | 新增 KPI 时加定义 |

三层**互不引用对方的结论**：清单不写行数，快照不写结论，KPI 表不写行数。
所以"补了数据"这件事只需要在清单里把 `status` 从 `absent` 改成 `present`，
再重跑一次探测——**不需要改任何业务代码**。

## 工作流

### 步骤 1 — 先看库里现在有什么（唯一会连库的一步）

```bash
python3 scripts/availability_probe.py --fmt table
python3 scripts/availability_probe.py --dry-run        # 只看不写
python3 scripts/availability_probe.py --skip-mysql     # 只探时序库
```

输出会明确区分四种状态：`ingesting`（正在进数）、`empty`（表在但 0 行）、
`measurement_absent`（**这个 measurement 根本不存在**）、`not_materialized`
（按需计算、不做物化表）。最后两种是最容易被说错的，务必照着输出讲。

### 步骤 2 — 看总表，排优先级

```bash
python3 scripts/gap_report.py                      # 全部缺口，P0 在前
python3 scripts/gap_report.py --priority P0        # 只看首期必采
python3 scripts/gap_report.py --category F         # F 类 = 生产与 OEE
python3 scripts/gap_report.py --worst 10           # 按"能解锁多少 KPI"倒排
python3 scripts/gap_report.py --status absent      # 完全没影的
python3 scripts/gap_report.py --all --fmt csv      # 含已就绪项，导 Excel
```

**只有「会堵住哪些 KPI」这一列有决策价值**：补一项能同时解锁几个 KPI，
排序就出来了。

### 步骤 3 — 有人指定指标时，按 KPI 反查

```bash
python3 scripts/gap_for_kpi.py --kpi oee --fmt table
python3 scripts/gap_for_kpi.py --kpi oee.quality --fmt json
python3 scripts/gap_for_kpi.py --kpi all --fmt table   # 25 个 KPI 一览
python3 scripts/gap_for_kpi.py --list                  # 有哪些 KPI 可查
```

`--kpi oee` 会同时给出：三要素各自的状态与来源（`measured` / `proxy` / `none`）、
已经满足的项、还缺的项（按 P0→P2 排）、以及**逐条解锁动作**。
其中 `integer_output_allowed` 是硬开关：**`false` 就意味着禁止输出 OEE 整值**，
原因原样引用即可，不要自己找台阶。

### 步骤 4 — 改完清单后自检

```bash
python3 scripts/manifest_lint.py            # 有问题退出码 1
python3 scripts/manifest_lint.py --strict   # 快照过期也算失败
```

### 步骤 5 — 回答"要补什么"时的固定三段

1. **现状**：引用 `availability_probe.py` 的实测行数与状态，不引用记忆里的数字。
2. **缺口**：引用 `gap_for_kpi.py` 的 P0 项与解锁动作。
3. **边界**：明确说出"在补齐之前，这个指标只能给就绪度/代理值，不能给整值"。

## 6 个必须先绕开的坑

1. **表建了 ≠ 有数据**。`equipment_status` / `equipment_alarm` 是**在 DDL 里存在、
   在时序库里根本不存在这个 measurement**。说"可用率数据为空"是错的，
   正确说法是"没有这个数据流"。
2. **别拿字段数当行数**。`equipment_ts_reject` 全字段计数是 21,600，
   真实行数是 **4,320**（4,320 × 5 个字段）。计数必须钉死一个 `_field`。
3. **`schema.measurementFieldKeys` 的 `start` 只吃 duration 字面量**（`-30d`）。
   本项目数据停在 2026-08-01，相对窗口一律查空。要走绝对时间窗，直接用
   `from() |> range(start: 1970-01-01T00:00:00Z) |> distinct()`。
4. **`first()`/`last()` 需要 `_value` 列存在**。只 `keep(columns:["_time"])`
   再 `first()` 会报 `no column "_value" exists`。
5. **清单的 `status` 是判定，不是观测**。`partial` 不等于"行数少"，而是
   "有代理信号但语义不全"（如真空度只拿得到设定值）。把它当"快好了"是最常见的误读。
6. **代理永远不能升级成就绪**。代理路径在 `cc_kpi.status()` 里被硬封顶为
   `partial`；只要 `source == "proxy"`，任何 KPI 都不允许出整值。

## 当前客观事实（2026-08-01 实测）

| measurement | 行数 | series | 状态 |
|---|---|---|---|
| `equipment_ts` | 208,527 | 75 | ingesting（`paramValue`） |
| `equipment_ts_reject` | 4,320 | 3 | ingesting |
| `equipment_status` | 0 | 0 | **measurement_absent** |
| `equipment_alarm` | 0 | 0 | **measurement_absent** |
| `equipment_ts_1m` | — | — | not_materialized（查询时用 `aggregateWindow` 算） |

- 清单 **83 项**：已有真实数据 5 · 可计算 2 · 只有代理 15 · 表已建但 0 行 2 · 完全没有 59
- 点位 **78 个**，其中可统计 **22**、必须跳过 **56**（哨兵值 −10000000 / 恒定 / 全无效）
- 规范限 **20 条**，同时有 LSL+USL 的 **13** 条，`source` 声明为工程值的 **0** 条
- `takt_time_s` = **null**（理论节拍要 MES 提供，不能拿中位数反推）
- KPI 注册表 **25 个**：就绪 5 · 部分就绪 7 · 阻塞 13
- **OEE 整值：禁止输出**（三要素分别 partial / blocked / blocked）

## 红线

- **不臆造行数**。任何"有多少数据"的说法必须来自 `availability_probe.py` 的当次输出。
- **不把 `measurement_absent` 说成"空表"**，也不说成"正在采集”。
- **不输出 OEE 整值**，哪怕有人反复要求——`integer_output_allowed=false` 是结论，不是建议。
- **不给补齐时间表**。"补哪几项"是这个技能的职责，"什么时候能补上"取决于现场，
  不要编。
- **不修改 `conf/cc_collection_manifest.json` 的 `status` 来迎合提问**。状态只在
  真接上数据、且探测到行数之后才改。
- 凭据只从 `CC_INFLUXDB_TOKEN` / `conf/ts_sink.json` 读，任何输出前都要过
  `cc_env.redact()`。

## 与其它技能的关系

| 技能 | 分工 |
|---|---|
| `cc-point-catalog` | 查点位的语义、单位、`valueMode`；本技能只引用它的结论 |
| `cc-data-quality` | 查"已采到的数据对不对"；本技能查"该采的有没有采" |
| `cc-cycle-time` | 算循环时间与停机；本技能告诉它缺哪些输入 |
| `cc-oee` | 出三要素与六大损失；阻塞理由原样取自本技能 |
| `cc-downtime` | 出停机事件；`source=inferred` 还是 `mes` 由本技能的第 59 项状态决定 |

## 环境变量

| 变量 | 用途 | 缺省行为 |
|---|---|---|
| `CC_INFLUXDB_TOKEN` | 探测时序库 | 回落到 `conf/ts_sink.json`；两者都没有时报错退出 |
| `CC_PROJECT_ROOT` | 覆盖仓库根目录 | 按脚本位置向上推断 |
