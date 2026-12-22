---
name: die-casting-param
description: >-
  压铸参数Agent（08-压铸集群，优先级 P1）。压射曲线+模温+真空度与铸造缺陷关联
  当用户需要在汽车制造场景下做一体化压铸相关的数据分析、异常诊断、根因定位与改善建议时使用；
  支持从 TDengine 时序数据库、MySQL 关系库或 CSV 文件读取数据。
allowed-tools: Read, Write, Edit, Bash, Glob, Grep
agent_created: true
---

# 压铸参数Agent

## 一、这个 Agent 解决什么

| 项 | 内容 |
|---|---|
| 所属层级 | 08-压铸集群 |
| 应用场景/工序 | 一体化压铸 |
| 核心能力 | 压射曲线+模温+真空度与铸造缺陷关联 |
| 关键价值 | 气孔缺陷下降40% |
| 优先级 | P1 |
| 复用性 | 复用漂移检测 |
| 数据性质 | 内部 |

**目标验收口径**：气孔缺陷下降 ≥ 40%。

## 二、什么时候用

出现以下任一情况时启用本 Agent：

1. 需要一体化压铸的实时/离线数据分析；
2. 相关指标出现漂移、越限、趋势异常，需要定位根因；
3. 需要按工艺窗口判定工序是否受控，并给出可执行的改善动作；
4. 需要周期性输出该工序的诊断报告（班次/日/周）。

**不适用**：与一体化压铸无关的通用数据分析；单纯的数据搬运与格式转换。

## 三、数据来源

本 Agent 支持三种数据源，通过 `scripts/datasource.py` 统一接入，**换数据源不改分析逻辑**：

| 数据源 | 说明 | 依赖 |
|---|---|---|
| TDengine | 时序库，走 REST SQL 接口（`/rest/sql`） | 仅标准库（urllib） |
| MySQL | 关系库，业务/检验/工单数据 | PyMySQL（未装则降级为 CSV） |
| CSV | 离线文件，兜底与单测基线 | 无 |

默认数据表：`die_casting`

**本 Agent 声明的接入数据**：压射曲线/模温/真空度、铸造缺陷检测

**上游系统**：压铸机PLC、模具传感器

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
3. **跑分析**：执行 `python scripts/run.py --table die_casting --out out/`，
   引擎会依次完成 指标统计 → 阈值判定 → 根因分层 → 健康评分 → 报告渲染。
4. **读报告**：产出 `out/<agent>_<时间戳>.md` 与 `.json`。
   Markdown 面向人，JSON 面向下游 Agent / 看板。
5. **给动作**：按报告里的 `recommended_actions` 与 `root_causes[].action` 落地，
   高风险项必须走人工确认（参照决策验证 Agent 的门槛规则）。

## 五、指标与工艺窗口

| 列名 | 指标 | 单位 | 控制限 | 权重 |
|---|---|---|---|---|
| `shot_velocity` | 压射速度 | m/s | LSL=3.0 / USL=6.0 / 漂移窗=25 | 0.25 |
| `intensify_pressure` | 增压压力 | MPa | LSL=60 / USL=100 / 漂移窗=25 | 0.30 |
| `mold_temp` | 模温 | ℃ | LSL=180 / USL=240 / 漂移窗=25 | 0.30 |
| `vacuum_degree` | 真空度 | kPa | LSL=5 / 漂移窗=25 | 0.25 |
| `porosity` | 气孔率 | % | USL=2.0 | 0.40 |

> 控制限为行业通用工艺窗口，**现场实测后必须按 FMEA / 控制计划覆盖**，
> 不要直接把示例值当验收依据。

## 六、根因规则

| # | 根因 | 机器条件 | 置信度 |
|---|---|---|---|
| 1 | 模温偏低（气孔缺陷主因） | `mold_temp trend_down -0.02` | 0.88 |
| 2 | 真空度不足（卷气形成气孔） | `vacuum_degree lt 5` | 0.85 |
| 3 | 压射速度偏低（充填不足） | `shot_velocity lt 3.0` | 0.82 |
| 4 | 气孔率超标 | `porosity gt 2.0` | 0.85 |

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

- **健康**：维持压射参数与模温窗口，按模次抽检。
- **关注**：加密模温与真空度采样。
- **预警**：调参复位并做首件 X-Ray 确认。
- **严重**：停线排查压铸机与模具真空系统，隔离可疑铸件。

## 八、领域参考

- 复用漂移检测能力，压铸核心耦合：压射曲线 × 模温 × 真空度 → 气孔率。
- 目标：气孔缺陷下降 40%。
- 一体化压铸件尺寸大，模温均匀性是关键，建议多点测温。

更完整的工艺背景、判据出处与常见误区见 `references/domain.md`。

## 九、目录结构

```
die-casting-param/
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
    └── die_casting.csv       # 示例数据（可直接跑通）
```

## 十、快速开始

```bash
cd die-casting-param
python scripts/gen_sample.py                 # 生成示例 CSV
python scripts/run.py --table die_casting --out out/
# 换 TDengine：
#   set AGENT_DATASOURCE=tdengine && set TDENGINE_URL=http://127.0.0.1:6041
# 换 MySQL：
#   set AGENT_DATASOURCE=mysql
python scripts/run.py --table die_casting --out out/
```

## 十一、约束

- **不做数据源写入**：本 Agent 只读，写回由平台侧统一负责。
- **不擅自放宽判废线**：控制限变更必须走控制计划变更流程并留痕。
- **安全相关特性零容忍**：涉及安全件/内短路/析锂等特性时，
  命中即拦截，不允许"观察一个班次"。
- **报告必须留痕**：每次诊断报告落盘归档，作为合规证据链的一部分。
- **危险动作需人工确认**：停线、报废、召回复等动作只出建议，不自动执行。
