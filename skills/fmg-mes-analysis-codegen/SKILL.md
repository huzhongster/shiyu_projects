---
name: fmg-mes-analysis-codegen
description: 按 CSV 的字段元信息（数据字典里的类型与注释、空值率、distinct 数）自动判定每列是数值/分类/编码/时间/标识，生成一份只依赖标准库、可读可改的自包含 Python 分析脚本，并可直接执行输出描述统计、10 段直方图（含双峰提示）、Cp/Cpk、Pareto、合格率与分组对比；常量列与全空列会被自动剔除并在结论里声明。当需要做分布/偏大偏小/能力/占比/分组对比而现有技能给不出代码时使用。
entry: scripts/codegen.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-analysis-codegen/scripts/codegen.py`。
> 不带参数打印能力总览。

# 元技能④：按字段元信息生成分析代码

## 为什么不是「模型随手写段 pandas」

模型现场写的代码有三个老毛病：**列名靠猜**、悄悄把常量列当数据、结论里不说样本
范围。本技能把三件事钉死：

1. **列类型来自元信息**，不是猜：`ProgramCode` 在字典里是 `int`，但只有 10 个取值
   → 它是**编码**，当分类用（`pareto`/分组），拿去算均值毫无意义。
2. **不可用的列显式剔除**：全空列、常量列、唯一标识列一律进 `SKIPPED`，并在结论
   开头声明。`GlueSpeed` 有 ~4% 空值，分母用总数还是非空数必须写清楚。
3. **代码可读、可改、可复跑**：生成的是普通 Python 脚本，不是黑盒。工艺同事觉得
   合格口径不对，直接改脚本里的 `ok_tokens` 再跑。

## 生成产物落在哪

```text
log/output/codegen-20261124-141825/
└── analyze.py     ← 自带数据源路径与列清单，`python analyze.py` 即可复跑
```

**不会**写项目根、不会写 `skills/`。生成的脚本只允许 import 白名单模块
（`csv/sys/math/statistics/json/argparse/datetime/collections`），生成后由本技能
自动校验一遍 —— 保证「动态生成代码」不会变成「动态执行任意代码」。

## 子命令

| 子命令 | 用途 |
|---|---|
| `plan --csv <文件> [--sample 500]` | 逐列给出类型 / 空值率 / distinct / 可用性判定 |
| `gen --csv <文件> [--metric all] [--group C] [--col C --lsl --usl]` | 生成脚本并打印源码 |
| `run --csv <文件> [...]` | 生成 + 执行 + 输出结论（默认，省调用预算） |
| `metrics` | 列出可用指标 |
| `triage` | 异常处置流程 |

### 指标

| 指标 | 输出 | 何时用 |
|---|---|---|
| `describe` | N / 均值 / 标准差 / CV / P25·P50·P75 / min·max / 异常值数 | 先看量级与离散度 |
| `hist` | 10 段 ASCII 直方图 + **疑似双峰**提示 | 分布「偏大/偏小/不稳定」的第一手证据 |
| `cpk` | Cp / Cpk + 充足(≥1.33) / 勉强(≥1.0) / 不足 判定 | 需要能力结论时；**必须先有 LSL/USL** |
| `pareto` | 分类列 Top-15 取值 + 占比 + 累计 | 不良/返修/NG 归因 |
| `quality` | 合格数 / 不合格数 / 合格率 | Result 类列（`1`/`OK`/`合格` 记为合格） |
| `group` | 按分组列（2~30 个取值）逐组 N/均值/标准差/Cpk | 怀疑**混批**：分设备、分程序、分班次 |

## 三条硬约束

1. **限值不许猜**。`--lsl/--usl` 只能来自工艺卡。没给就输出「未给 LSL/USL，跳过
   Cpk」，宁可不给能力结论，也不编一个 ±0.2 的容差算出漂亮的 Cpk。
2. **常量列不参与任何统计**。全空列 / 常量列 / 唯一标识列进 `SKIPPED`；如果所有列
   都被剔除，直接提示「该 CSV 在时间窗内没有变化，换时间窗或换列重导」，禁止在这
   样的数据上讲「稳定」。
3. **N < 30 只描述不判定**。样本不足时脚本自己打告警，Cpk 与合格率不可信。

## 从「字段元信息」到「代码」的判定表

| 元信息信号 | 判定 | 生成代码里的处理 |
|---|---|---|
| 字典类型 `decimal/numeric/float/money` 且 95% 可转数值 | `numeric` | 进 describe / hist / cpk / group |
| 字典类型 `int/bigint/smallint` 且 distinct ≤ 30 | `categorical` | 进 pareto，可作分组列（编码不是量值） |
| 列名整词为 `Id/Code/No/Barcode/Serial` 且近乎唯一 | `id` | 剔除（自增编码算均值会得出荒谬结论） |
| 非数值且列名以 `Time/Date/At` 结尾 | `datetime` | 可作分组列（趋势/按天对比） |
| distinct = 1 | 常量 | 剔除并声明 |
| 非空 = 0 | 全空 | 剔除并声明 |
| 列名含 `Result/Status/Judge/结论/判定` | 疑似判定列 | 进 `quality` |

> 字典注释也会带进 `plan` 表：`GlueWidth | numeric | 涂胶宽度`，让人一眼确认列选
> 对了。CSV 旁有导出时写的 `.meta.json` 才能关联字典；没有则退化为按值推断。

## 典型链路

```bash
# 1) 先规划：看清楚哪些列能用、哪些被剔除
python skills/fmg-mes-analysis-codegen/scripts/codegen.py plan \
    --csv data/exports/<批次>/Pack_GlueData.csv

# 2) 全量跑（无能力结论）
python skills/fmg-mes-analysis-codegen/scripts/codegen.py run \
    --csv data/exports/<批次>/Pack_GlueData.csv --metric all --group ProgramCode

# 3) 有工艺限值才算 Cpk
python skills/fmg-mes-analysis-codegen/scripts/codegen.py run \
    --csv data/exports/<批次>/Pack_GlueData.csv \
    --metric cpk,group --col GlueWidth --lsl 3.8 --usl 4.2 --group ProgramCode
```

## 异常处置（遇见异常怎么办）

> 可执行版本：`python skills/fmg-mes-analysis-codegen/scripts/codegen.py triage [--issue 关键词]`

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 无 CSV / 无可用列 / 生成脚本执行失败却仍报了数 | 立即 | 数据管理员 + IT |
| 重要 | 样本量 < 30 仍用 Cpk 下结论 / 未给限值却出现能力结论 | 24 小时内 | 工艺 |
| 提示 | 限值缺失、分组过多只取前 30 组 | 记入周报 | 工艺 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| CSV 不存在或为空 | 输出「文件不存在」/「CSV 只有表头」 | 阻断 | 先用 `fmg-mes-csv-export export` 落盘；不要手工造 CSV | 数据管理员 | 立即 |
| 全列被判定为常量 | `plan` 里可用列为空 | 重要 | 该时间窗内数据无变化：换窗口或换列重导 | 数据管理员 | 24 小时内 |
| Cpk 未计算 | 输出「未给 LSL/USL，跳过 Cpk」 | 提示 | 从工艺卡取上下限，用 `--lsl/--usl` 重跑；**不要凭空设限值** | 工艺 | 记入周报 |
| 样本量过小 | 输出里 `N < 30` 告警 | 重要 | 只报描述统计，不下能力结论；或扩大时间窗 | 工艺 | 24 小时内 |
| 疑似双峰 | 直方图下方「疑似双峰」提示 | 重要 | 按分组列（设备/程序/班次）拆开再算，别把两组当一组 | 工艺 + 设备 | 24 小时内 |
| 合格率口径存疑 | `GluingPathResult` 出现 `RETRY`/`3` 等未识别取值 | 重要 | 先 `distinct` 验证字典语义，再改脚本里的 `ok_tokens` | 工艺 | 24 小时内 |
| 生成脚本执行失败 | 输出含 Traceback | 提示 | `gen` 出脚本后手工检查；失败原文上报 IT，**不要因此改结论** | 数据管理员 | 记入周报 |

### 处置原则

1) **先定性**：生成的代码跑挂了是**工具问题**，不是数据问题，两者分开记录。
2) **再止损**：发现结论建立在常量列、截断样本或猜测的限值上，立即回收重出。
3) **后固化**：把 `analyze.py` 的路径 + 口径（时间窗、限值来源、剔除列）写进结论
   的「证据」段。

### 脚本失败怎么办

> 脚本跑不动属于**工具问题**，不要当成数据问题下结论。

| 现象 | 退出码 | 判定 | 处置 |
|---|---|---|---|
| `错误：文件不存在：x.csv` | 2 | 路径不对 | 用 `data/exports/` 下的真实文件名；相对路径以项目根为基准 |
| `错误：CSV 只有表头或为空` | 2 | 导出时 0 行 | 放宽时间窗先跑通链路，再逐步收窄 |
| CSV 里是 `MOCK-CODE-*` 或数值整齐等差 | 0 | 上游连到了镜像 / 假数据库（`pyodbc/pymssql 均不可用` 时的降级产物不应走到这里） | 只当链路联调；禁止把这份 CSV 的分析结果当业务结论 |
| `错误：CSV 里没有分组列 X` | 2 | `--group` 写错 | 以 `plan` 表里的列名为准 |
| `错误：未知指标 X` | 2 | 指标名拼错 | 跑 `metrics` 看可用指标 |
| `错误：生成脚本出现非白名单 import` | 2 | 模板被改坏 | 恢复模板；白名单在文件头 `IMPORT_WHITELIST` |
| `## 执行超时（>Ns）` | 0 / 3 | CSV 行数过多 | 缩小 `--max-rows` 重导，或手工 `python analyze.py` 观察 |
| `## 生成脚本执行失败（退出码 n）` | 0 / 3 | 生成的代码有缺陷 | 看 stderr；`--strict` 时 exit 3。**不要据此改数据结论** |
| `## 没有任何可用列` | 0 | 全列常量/全空 | 换时间窗或换列重导 |

> 拿不准就先空参数跑一次，看「## 子命令」里有哪些能力。
