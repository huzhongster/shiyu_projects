---
name: 8d-problem
description: >-
  8D问题项目Agent（04-项目管理，优先级 P0）。8D自动启动、D1-D8引导、根因分析辅助（鱼骨图/5Why）、报告生成、经验沉淀
  当用户需要在汽车制造场景下做质量问题8D闭环相关的数据分析、异常诊断、根因定位与改善建议时使用；
  支持从 TDengine 时序数据库、MySQL 关系库或 CSV 文件读取数据。
allowed-tools: Read, Write, Edit, Bash, Glob, Grep
agent_created: true
---

# 8D问题项目Agent

## 一、这个 Agent 解决什么

| 项 | 内容 |
|---|---|
| 所属层级 | 04-项目管理 |
| 应用场景/工序 | 质量问题8D闭环 |
| 核心能力 | 8D自动启动、D1-D8引导、根因分析辅助（鱼骨图/5Why）、报告生成、经验沉淀 |
| 关键价值 | 8D从罚款工具到改善引擎 |
| 优先级 | P0 |
| 复用性 | 复用质量知识图谱 |
| 数据性质 | 内部 |

**目标验收口径**：8D 闭环率提升；重复发生率下降；经验教训可复用。

## 二、什么时候用

出现以下任一情况时启用本 Agent：

1. 需要质量问题8D闭环的实时/离线数据分析；
2. 相关指标出现漂移、越限、趋势异常，需要定位根因；
3. 需要按工艺窗口判定工序是否受控，并给出可执行的改善动作；
4. 需要周期性输出该工序的诊断报告（班次/日/周）。

**不适用**：与质量问题8D闭环无关的通用数据分析；单纯的数据搬运与格式转换。

## 三、数据来源

本 Agent 支持三种数据源，通过 `scripts/datasource.py` 统一接入，**换数据源不改分析逻辑**：

| 数据源 | 说明 | 依赖 |
|---|---|---|
| TDengine | 时序库，走 REST SQL 接口（`/rest/sql`） | 仅标准库（urllib） |
| MySQL | 关系库，业务/检验/工单数据 | PyMySQL（未装则降级为 CSV） |
| CSV | 离线文件，兜底与单测基线 | 无 |

默认数据表：`eight_d`

**本 Agent 声明的接入数据**：质量异常记录、8D报告、根因分析案例库、经验教训知识

**上游系统**：QMS、平台知识图谱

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
3. **跑分析**：执行 `python scripts/run.py --table eight_d --out out/`，
   引擎会依次完成 指标统计 → 阈值判定 → 根因分层 → 健康评分 → 报告渲染。
4. **读报告**：产出 `out/<agent>_<时间戳>.md` 与 `.json`。
   Markdown 面向人，JSON 面向下游 Agent / 看板。
5. **给动作**：按报告里的 `recommended_actions` 与 `root_causes[].action` 落地，
   高风险项必须走人工确认（参照决策验证 Agent 的门槛规则）。

## 五、指标与工艺窗口

| 列名 | 指标 | 单位 | 控制限 | 权重 |
|---|---|---|---|---|
| `d_step_progress` | D 步骤进度 | 步 | LSL=8 / USL=8 | 0.45 |
| `open_days` | 问题开启天数 | 天 | USL=30 / 漂移窗=20 | 0.35 |
| `root_cause_depth` | 根因分析深度（5Why 层数） | 层 | LSL=3 | 0.25 |
| `recurrence_rate` | 问题重复发生率 | % | USL=5 | 0.35 |

> 控制限为行业通用工艺窗口，**现场实测后必须按 FMEA / 控制计划覆盖**，
> 不要直接把示例值当验收依据。

## 六、根因规则

| # | 根因 | 机器条件 | 置信度 |
|---|---|---|---|
| 1 | D 步骤停滞（闭环中断） | `d_step_progress lt 8` | 0.88 |
| 2 | 问题超期未闭环 | `open_days gt 30` | 0.85 |
| 3 | 根因分析过浅（未到系统层） | `root_cause_depth lt 3` | 0.80 |
| 4 | 问题重复发生（措施无效） | `recurrence_rate gt 5` | 0.88 |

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

- **健康**：按 8D 流程归档，经验教训入库知识图谱。
- **关注**：复核 D4 根因与 D6 有效性验证。
- **预警**：重新做根因分析并横向展开，通知跨部门协同。
- **严重**：升级至质量负责人，评估是否需要召回或客户通报。

## 八、领域参考

- 输入：质量异常记录、8D 报告、根因分析案例库、经验教训知识。
- 系统：QMS、平台知识图谱。
- 定性：8D 从罚款工具变成改善引擎 —— 关键在 D4 根因与 D6 验证。

更完整的工艺背景、判据出处与常见误区见 `references/domain.md`。

## 九、目录结构

```
8d-problem/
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
    └── eight_d.csv       # 示例数据（可直接跑通）
```

## 十、快速开始

```bash
cd 8d-problem
python scripts/gen_sample.py                 # 生成示例 CSV
python scripts/run.py --table eight_d --out out/
# 换 TDengine：
#   set AGENT_DATASOURCE=tdengine && set TDENGINE_URL=http://127.0.0.1:6041
# 换 MySQL：
#   set AGENT_DATASOURCE=mysql
python scripts/run.py --table eight_d --out out/
```

## 十一、约束

- **不做数据源写入**：本 Agent 只读，写回由平台侧统一负责。
- **不擅自放宽判废线**：控制限变更必须走控制计划变更流程并留痕。
- **安全相关特性零容忍**：涉及安全件/内短路/析锂等特性时，
  命中即拦截，不允许"观察一个班次"。
- **报告必须留痕**：每次诊断报告落盘归档，作为合规证据链的一部分。
- **危险动作需人工确认**：停线、报废、召回复等动作只出建议，不自动执行。
