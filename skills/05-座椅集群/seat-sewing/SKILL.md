---
name: seat-sewing
description: >-
  座椅缝纫质量Agent（05-座椅集群，优先级 P1）。缝纫机参数+断针检测联动
  当用户需要在汽车制造场景下做面套缝纫相关的数据分析、异常诊断、根因定位与改善建议时使用；
  支持从 TDengine 时序数据库、MySQL 关系库或 CSV 文件读取数据。
allowed-tools: Read, Write, Edit, Bash, Glob, Grep
agent_created: true
---

# 座椅缝纫质量Agent

## 一、这个 Agent 解决什么

| 项 | 内容 |
|---|---|
| 所属层级 | 05-座椅集群 |
| 应用场景/工序 | 面套缝纫 |
| 核心能力 | 缝纫机参数+断针检测联动 |
| 关键价值 | 漏检率下降50% |
| 优先级 | P1 |
| 复用性 | 新模板 |
| 数据性质 | 内部 |

**目标验收口径**：漏检率下降 ≥ 50%。

## 二、什么时候用

出现以下任一情况时启用本 Agent：

1. 需要面套缝纫的实时/离线数据分析；
2. 相关指标出现漂移、越限、趋势异常，需要定位根因；
3. 需要按工艺窗口判定工序是否受控，并给出可执行的改善动作；
4. 需要周期性输出该工序的诊断报告（班次/日/周）。

**不适用**：与面套缝纫无关的通用数据分析；单纯的数据搬运与格式转换。

## 三、数据来源

本 Agent 支持三种数据源，通过 `scripts/datasource.py` 统一接入，**换数据源不改分析逻辑**：

| 数据源 | 说明 | 依赖 |
|---|---|---|
| TDengine | 时序库，走 REST SQL 接口（`/rest/sql`） | 仅标准库（urllib） |
| MySQL | 关系库，业务/检验/工单数据 | PyMySQL（未装则降级为 CSV） |
| CSV | 离线文件，兜底与单测基线 | 无 |

默认数据表：`seat_sewing`

**本 Agent 声明的接入数据**：缝纫机参数、断针检测信号

**上游系统**：缝纫机PLC、传感器

环境变量（或同目录 `datasource.json`）：

```
TDENGINE_URL=http://127.0.0.1:6041
TDENGINE_USER=root
TDENGINE_PASS=taosdata
TDENGINE_DB=factory

MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
MYSQL_USER=root
MYSQL_PASSWORD=
MYSQL_DB=mes

AGENT_DATASOURCE=csv
AGENT_CSV_ROOT=./data
```

## 四、执行步骤

1. **确认数据源**：读取 `datasource.json` 或环境变量，确定走 TDengine / MySQL / CSV。
   连接探测失败时，先跑 `python scripts/datasource.py` 自检。
2. **取数**：按 `rules.json` 里声明的 `metrics` 列名拉取数据；
   建议带时间窗（班次/日），单次样本量不低于漂移窗口的 3 倍。
3. **跑分析**：执行 `python scripts/run.py --table seat_sewing --out out/`，
   引擎会依次完成 指标统计 → 阈值判定 → 根因分层 → 健康评分 → 报告渲染。
4. **读报告**：产出 `out/<agent>_<时间戳>.md` 与 `.json`。
   Markdown 面向人，JSON 面向下游 Agent / 看板。
5. **给动作**：按报告里的 `recommended_actions` 与 `root_causes[].action` 落地，
   高风险项必须走人工确认（参照决策验证 Agent 的门槛规则）。

## 五、指标与工艺窗口

| 列名 | 指标 | 单位 | 控制限 | 权重 |
|---|---|---|---|---|
| `stitch_density` | 针距密度 | 针/10cm | LSL=35 / USL=50 / 漂移窗=25 | 0.30 |
| `thread_tension` | 线张力 | cN | LSL=120 / USL=220 / 漂移窗=25 | 0.30 |
| `speed` | 缝纫速度 | rpm | LSL=1500 / USL=3500 / 漂移窗=25 | 0.20 |
| `needle_break` | 断针次数 | 次 | USL=0 | 0.40 |
| `defect_rate` | 缝纫不良率 | % | USL=2.0 | 0.35 |

> 控制限为行业通用工艺窗口，**现场实测后必须按 FMEA / 控制计划覆盖**，
> 不要直接把示例值当验收依据。

## 六、根因规则

| # | 根因 | 机器条件 | 置信度 |
|---|---|---|---|
| 1 | 断针（缝纫机参数与面料不匹配） | `needle_break gt 0` | 0.92 |
| 2 | 线张力漂移（浮线/跳针） | `thread_tension trend_up 0.04` | 0.82 |
| 3 | 针距密度偏离（外观不良） | `stitch_density lt 35` | 0.80 |

规则的机器可执行定义在 `rules.json` 的 `root_causes` 字段，
可在不改代码的前提下增删规则、调整阈值。

## 七、健康分与分级

健康分 = 100 − Σ(命中信号权重 × 100)，下限 0，分四档：

| 分级 | 分数区间 | 处置基调 |
|---|---|---|
| 健康 | ≥ 90 | 按常规点检执行 |
| 关注 | 75 – 89 | 加密采样，观察一个班次 |
| 预警 | 60 – 74 | 输出改善清单，指定责任人与验证节点 |
| 严重 | < 60 | 停线排查 / 隔离批次 / 升级决策 |

各分级的建议动作在 `rules.json` 的 `actions` 字段。

- **健康**：按常规抽检执行面套外观检查。
- **关注**：复线张力与针距，观察一个班次。
- **预警**：停机调校并做首件全检，确认后恢复。
- **严重**：停线排查缝纫机，返工已缝制面套并全数复检。

## 八、领域参考

- 新模板类 Agent，不直接复用其他域，但沿用统一数据接入与分析引擎。
- 目标：漏检率下降 50%。
- 断针检测信号建议走硬件中断，与参数数据同窗对齐分析。

更完整的工艺背景、判据出处与常见误区见 `references/domain.md`。

## 九、目录结构

```
seat-sewing/
├── SKILL.md              # 本文件
├── skill.json            # 机器可读元数据（供平台编排/市场解析）
├── rules.json            # 指标控制限 + 根因规则 + 分级动作
├── datasource.json       # 数据源配置样例（csv/tdengine/mysql 三种）
├── scripts/
│   ├── datasource.py     # 三数据源适配层（纯标准库）
│   ├── run.py            # 分析引擎 + CLI 入口
│   └── gen_sample.py     # 生成示例 CSV，用于离线自测
├── references/
│   └── domain.md         # 领域知识：工艺窗口、判据、常见误区
└── data/
    └── seat_sewing.csv       # 示例数据（可直接跑通）
```

## 十、快速开始

```bash
cd seat-sewing
python scripts/gen_sample.py                 # 生成示例 CSV
python scripts/run.py --table seat_sewing --out out/
# 换 TDengine：
#   set AGENT_DATASOURCE=tdengine && set TDENGINE_URL=http://127.0.0.1:6041
# 换 MySQL：
#   set AGENT_DATASOURCE=mysql
python scripts/run.py --table seat_sewing --out out/
```

## 十一、约束

- **不做数据源写入**：本 Agent 只读，写回由平台侧统一负责。
- **不擅自放宽判废线**：控制限变更必须走控制计划变更流程并留痕。
- **安全相关特性零容忍**：涉及安全件/内短路/析锂等特性时，
  命中即拦截，不允许"观察一个班次"。
- **报告必须留痕**：每次诊断报告落盘归档，作为合规证据链的一部分。
- **危险动作需人工确认**：停线、报废、召回复等动作只出建议，不自动执行。
