---
name: coating-quality
description: >-
  涂装工艺质量Agent（02-整车工艺，优先级 P1）。喷涂参数与漆膜质量关联、厚度/色差预测、颗粒缺陷归因、能耗优化
  当用户需要在汽车制造场景下做涂装车间相关的数据分析、异常诊断、根因定位与改善建议时使用；
  支持从 TDengine 时序数据库、MySQL 关系库或 CSV 文件读取数据。
allowed-tools: Read, Write, Edit, Bash, Glob, Grep
agent_created: true
---

# 涂装工艺质量Agent

## 一、这个 Agent 解决什么

| 项 | 内容 |
|---|---|
| 所属层级 | 02-整车工艺 |
| 应用场景/工序 | 涂装车间 |
| 核心能力 | 喷涂参数与漆膜质量关联、厚度/色差预测、颗粒缺陷归因、能耗优化 |
| 关键价值 | 漆膜不良下降40%，能耗下降 |
| 优先级 | P1 |
| 复用性 | 复用漂移检测 |
| 数据性质 | 内部 |

**目标验收口径**：漆膜不良率下降 ≥ 40%；色差 ΔE 一次合格率提升。

## 二、什么时候用

出现以下任一情况时启用本 Agent：

1. 需要涂装车间的实时/离线数据分析；
2. 相关指标出现漂移、越限、趋势异常，需要定位根因；
3. 需要按工艺窗口判定工序是否受控，并给出可执行的改善动作；
4. 需要周期性输出该工序的诊断报告（班次/日/周）。

**不适用**：与涂装车间无关的通用数据分析；单纯的数据搬运与格式转换。

## 三、数据来源

本 Agent 支持三种数据源，通过 `scripts/datasource.py` 统一接入，**换数据源不改分析逻辑**：

| 数据源 | 说明 | 依赖 |
|---|---|---|
| TDengine | 时序库，走 REST SQL 接口（`/rest/sql`） | 仅标准库（urllib） |
| MySQL | 关系库，业务/检验/工单数据 | PyMySQL（未装则降级为 CSV） |
| CSV | 离线文件，兜底与单测基线 | 无 |

默认数据表：`coating_process`

**本 Agent 声明的接入数据**：喷涂参数（流量/雾化/静电/炉温）、漆膜厚度检测、色差检测、颗粒缺陷记录

**上游系统**：喷涂机器人、烘房PLC、漆膜检测仪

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
3. **跑分析**：执行 `python scripts/run.py --table coating_process --out out/`，
   引擎会依次完成 指标统计 → 阈值判定 → 根因分层 → 健康评分 → 报告渲染。
4. **读报告**：产出 `out/<agent>_<时间戳>.md` 与 `.json`。
   Markdown 面向人，JSON 面向下游 Agent / 看板。
5. **给动作**：按报告里的 `recommended_actions` 与 `root_causes[].action` 落地，
   高风险项必须走人工确认（参照决策验证 Agent 的门槛规则）。

## 五、指标与工艺窗口

| 列名 | 指标 | 单位 | 控制限 | 权重 |
|---|---|---|---|---|
| `flow_rate` | 涂料流量 | ml/min | LSL=180 / USL=300 / 漂移窗=25 | 0.20 |
| `atomization` | 雾化压力 | bar | LSL=3.0 / USL=5.5 / 漂移窗=25 | 0.20 |
| `electrostatic` | 静电电压 | kV | LSL=60 / USL=90 / 漂移窗=25 | 0.15 |
| `oven_temp` | 烘房温度 | ℃ | LSL=135 / USL=155 / 漂移窗=25 | 0.25 |
| `film_thickness` | 漆膜厚度 | μm | LSL=90 / USL=130 | 0.35 |
| `color_delta_e` | 色差 ΔE |  | USL=1.0 | 0.30 |
| `particle_defect` | 颗粒缺陷数 | 个 | USL=3 | 0.30 |

> 控制限为行业通用工艺窗口，**现场实测后必须按 FMEA / 控制计划覆盖**，
> 不要直接把示例值当验收依据。

## 六、根因规则

| # | 根因 | 机器条件 | 置信度 |
|---|---|---|---|
| 1 | 漆膜偏薄（流量/雾化不匹配） | `film_thickness lt 90` | 0.85 |
| 2 | 色差超差（静电/流量组合漂移） | `color_delta_e gt 1.0` | 0.80 |
| 3 | 烘房温度漂移（固化不足/过烘） | `oven_temp trend_up 0.015` | 0.82 |
| 4 | 颗粒缺陷突增（环境洁净度劣化） | `particle_defect gt 3` | 0.78 |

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

- **健康**：维持喷涂参数窗口，按班次抽检膜厚与色差。
- **关注**：加密膜厚/色差检测，观察一个班次。
- **预警**：调参复位并做首件膜厚色差确认，同时排查烘房控温。
- **严重**：停线排查喷涂与烘房回路，返修已涂车身并全数复检。

## 八、领域参考

- 输入：喷涂参数（流量/雾化/静电/炉温）、漆膜厚度、色差、颗粒缺陷记录。
- 系统：喷涂机器人、烘房 PLC、漆膜检测仪。
- 目标：漆膜不良下降 40%，能耗同步下降。

更完整的工艺背景、判据出处与常见误区见 `references/domain.md`。

## 九、目录结构

```
coating-quality/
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
    └── coating_process.csv       # 示例数据（可直接跑通）
```

## 十、快速开始

```bash
cd coating-quality
python scripts/gen_sample.py                 # 生成示例 CSV
python scripts/run.py --table coating_process --out out/
# 换 TDengine：
#   set AGENT_DATASOURCE=tdengine && set TDENGINE_URL=http://127.0.0.1:6041
# 换 MySQL：
#   set AGENT_DATASOURCE=mysql
python scripts/run.py --table coating_process --out out/
```

## 十一、约束

- **不做数据源写入**：本 Agent 只读，写回由平台侧统一负责。
- **不擅自放宽判废线**：控制限变更必须走控制计划变更流程并留痕。
- **安全相关特性零容忍**：涉及安全件/内短路/析锂等特性时，
  命中即拦截，不允许"观察一个班次"。
- **报告必须留痕**：每次诊断报告落盘归档，作为合规证据链的一部分。
- **危险动作需人工确认**：停线、报废、召回复等动作只出建议，不自动执行。
