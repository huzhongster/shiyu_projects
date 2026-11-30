---
name: fmg-mes-csv-export
description: 把一条只读查询落成可追溯的 CSV：UTF-8 BOM（Excel 直开不乱码）、同目录 .meta.json 记录 SQL 与列名行数 sha256、批次 manifest.json，并在导出时打印逐列画像标出常量列与全空列；另提供 verify 校验文件完整性与 list 列出历史批次。当需要把 MES 明细拿出来做离线分析、或要把某次取数的口径留档时使用。
entry: scripts/csv_export.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-csv-export/scripts/csv_export.py`。
> 不带参数打印能力总览。

# 元技能③：取数落 CSV

## 为什么不用「直接导出 Excel」

对话里拿到的数字没有留痕：三天后没人说得清那份 62% 的合格率是哪个时间窗、哪套
筛选条件、哪一版字典算出来的。本技能把**口径一并存下来**：

```text
data/exports/20261124-141522-glue-cpk/
├── Pack_GlueData.csv          ← UTF-8 BOM，Excel 双击直开
├── Pack_GlueData.meta.json    ← SQL、列名、行数、sha256、列画像、驱动、耗时
└── manifest.json              ← 本批次所有文件的清单
```

`verify` 用 `sha256` + 行数 + 列名三重复核，能查出「文件被谁改过」和「写到一半中
断」。

## 输出目录是**固定的**

只有四个白名单位置可写（与 `core/paths.py::DOWNLOAD_ROOTS` 一致）：

| 目录 | 用途 |
|---|---|
| `data/exports/<时间戳>[-标签]/` | **默认**；每次导出一个批次目录 |
| `tmp/` | 临时中转 |
| `log/output/` | 会话级产物 |
| `log/reports/` | 正式报表 |

`--out .` 或任何项目根 / 代码目录一律拒绝（`exit 2`）—— 项目根被污染过一次，
`check_skills.py` 会把它当回归失败。

## 子命令

| 子命令 | 用途 |
|---|---|
| `export --table T [--cols ..] [--from .. --to ..] [--max-rows N]` | 按表取数落盘 |
| `export --sql '<语句>' [--name x.csv]` | 按自备 SQL 落盘 |
| `verify --csv <文件>` | 校验行数 / 列名 / sha256 |
| `list [--limit 10]` | 列出最近批次 |
| `triage` | 异常处置流程 |

### 上限与截断

单文件缺省 20000 行。触顶时输出会写「**已截断**」—— 这类文件**不能当全量口径**
用：要么加大 `--max-rows`，要么先用 `sql-forge metric` 聚合再导。

### 导出时顺带打印的列画像

| 信号 | 含义 | 该怎么处理 |
|---|---|---|
| 常量列 | 整列同一值（传感器没接 / 字段写死） | 分析时剔除，不能称「稳定」 |
| 全空列 | `NULL` 占比 100% | 参与任何比率前必须剔除 |
| 空值率 > 0 | 分母到底是「非空数」还是「总数」 | 显式声明口径 |

这一步不能省：`GlueSpeed` 有 ~4% 空值，用总数做分母会把合格率系统性拉低。

## 典型链路

```bash
# 1) 落盘（自动带软删过滤与时间窗）
python skills/fmg-mes-csv-export/scripts/csv_export.py export \
    --table Pack_GlueData --cols GlueSpeed,GlueWidth,ProgramCode \
    --date-col GlueStartTime --from 2026-10-01 --to 2026-11-24 \
    --max-rows 8000 --tag glue-cpk

# 2) 校验
python skills/fmg-mes-csv-export/scripts/csv_export.py verify --csv data/exports/<批次>/Pack_GlueData.csv

# 3) 交给代码生成器分析
python skills/fmg-mes-analysis-codegen/scripts/codegen.py run \
    --csv data/exports/<批次>/Pack_GlueData.csv --metric all
```

## 异常处置（遇见异常怎么办）

> 可执行版本：`python skills/fmg-mes-csv-export/scripts/csv_export.py triage [--issue 关键词]`

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 越界写文件 / 手工伪造 CSV / 数据库不可用却给出了数字 | 立即 | 数据管理员 + IT |
| 重要 | 行数被截断后仍当全量用 / verify 校验失败 | 24 小时内 | 数据管理员 |
| 提示 | CSV 编码异常、批次目录堆积 | 记入周报 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 数据库不可用 | 输出「## 数据库不可用（工具问题，不是数据问题）」 | 阻断 | 装驱动 / 复核 `db.probe.ok`；**恢复前不得下结论**，也不要手工造 CSV 顶上 | 数据管理员 | 立即 |
| 导出路径越界 | 输出「--out 必须位于 …」 | 阻断 | 用默认批次目录；不要往项目根或 `frontend/` 写文件 | 数据管理员 | 立即 |
| 行数被截断 | 输出末尾出现「已截断」 | 重要 | 加大 `--max-rows` 或先聚合再导；已发出的结论需标注样本范围 | 数据管理员 | 24 小时内 |
| verify 校验失败 | 行数/列名/sha256 不一致 | 重要 | 文件被改过或写入中断：重导一次，并回溯引用过它的结论 | 数据管理员 | 24 小时内 |
| CSV 打开乱码 | Excel 中文变方块 | 提示 | 本技能写 UTF-8 BOM；若仍乱码说明被别处转存过，重导 | 数据管理员 | 记入周报 |
| 常量列 / 全空列 | 画像里 `常量=是` / `全空=是` | 重要 | 按数据缺失处置：查采集点，禁止填 0 | 数据管理员 + 设备 | 24 小时内 |

### 处置原则

1) **先定性**：环境问题（连不上、缺驱动）与数据问题分开记录，绝不混写。
2) **再止损**：发现结论建立在截断样本或常量列上，立刻回收并按正确口径重出。
3) **后固化**：把本次的批次目录 + 口径写进结论的「证据」段，便于复核。

### 脚本失败怎么办

> 脚本跑不动属于**工具问题**，不要当成数据问题下结论。

| 现象 | 退出码 | 判定 | 处置 |
|---|---|---|---|
| `## 数据库不可用（工具问题，不是数据问题）` | 0 | 缺驱动 / 连不上（`pyodbc/pymssql 均不可用`） | 装驱动、复核 `/health?deep=1`；**禁止**据此回答「没有数据」 |
| 导出结果里出现 `MOCK-CODE-*` | 0 | 连到了镜像 / 假数据库 | 只能验证链路与 CSV 格式，禁止当业务结论；换真实数据源重导 |
| `错误：--out 必须位于 …` | 2 | 目标目录不在白名单 | 用默认批次目录，或 `--out data/exports/自定义名` |
| `错误：请提供 --sql / --file / --table 之一` | 2 | 参数没给全 | 补 `--table` 或 `--sql` |
| `错误：<表> 没有列 X` | 2 | 列名写错 | 按提示里的真实列名重跑 |
| `## 0 行，未生成文件` | 0 | 时间窗内无数据 | 放宽时间窗跑通链路，再逐步收窄 |
| `## 导出失败` | 0 / 3 | SQL 执行错误 | 按提示修列名/语法；`--strict` 时 exit 3 |
| `## 缺少元信息` | 0 / 3 | 文件不是本技能导出的 | 用 `export` 重新导出（会自动写 `.meta.json`） |
| 校验失败且退出码 3 | 3 | 文件被改动或不完整 | 重导；已发出的结论回溯 |

> 拿不准就先空参数跑一次，看「## 子命令」里有哪些能力。
