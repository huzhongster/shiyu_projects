---
name: fmg-mes-sql-forge
description: 把自然语言或半结构化需求翻译成「列名经数据字典校验」的单条只读 SELECT，覆盖单列摘要、等宽直方图、合格率、Cpk 取数、Pareto、日趋势、分组对比、枚举分布与行数核查，并提供 SQL 只读自检（lint）与问句反查候选表。当现有业务技能没有现成口径、或需要为新问题临时构造查询时使用。
entry: scripts/sql_forge.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-sql-forge/scripts/sql_forge.py`。
> 不带参数打印「能力 / 子命令 / 依赖表」总览；本技能**不连库、不落盘**,只产出
> SQL，执行交给 `fmg-mes-db-read`，落 CSV 交给 `fmg-mes-csv-export`。

# 元技能①：只读 SQL 生成器（列名经字典校验）

## 为什么需要它

26 个业务技能覆盖的是**已知口径**。遇到「按 ProgramCode 分组的胶宽 Cpk」这种
组合问题，或一张从没用过的表，业务技能给不出 SQL，模型就容易凭印象写列名 ——
然后拿到 `Invalid column name` 或更糟：列名拼对了但语义猜错了。

本技能的定位是**把「写 SQL」这件事变成受控的模板填充**：

1. 所有列名必须来自 `skills/fmg-mes-dict/assets/data_dict.json`，写错直接 `exit 2`
   并列出真实列名；
2. 所有产出都过一遍只读守卫（单条 `SELECT`/`WITH`、禁写关键字、表名须在字典中）；
3. 模板只表达**口径**（分组、时间窗、软删、枚举判定），不替用户编造结论。

## 子命令

| 子命令 | 用途 |
|---|---|
| `catalog` | 列出全部模板与必需参数 |
| `build --table T [--cols a,b] [--where ..] [--order ..] [--top N]` | 自由拼一条查询 |
| `metric <模板> --table T [--col C] [--group G] [--from .. --to ..]` | 按分析口径生成 |
| `from-question "<问句>"` | 问句反查候选表 + 推荐命令（确定性打分，非 LLM 猜测） |
| `lint [--file q.sql]` | 已有 SQL 的只读自检 |
| `triage` | 异常处置流程 |

### 模板清单

| 模板 | 口径 | 典型用途 |
|---|---|---|
| `summary` | N / min / max / avg / stdev | 一眼看某列有没有量级异常 |
| `histogram` | 10 段等宽分箱 | 分布形态、双峰（= 混批） |
| `passrate` | `col = ok` 记合格 | 合格率（先 `distinct` 确认 1/2 语义） |
| `cpk-input` | 值 + 分组，`ORDER BY 值` | 导出 CSV 后算 Cp/Cpk |
| `pareto` | 分类计数降序 | 不良 Top-N |
| `trend` | 按天计数 + 均值 | 突变点定位（换程序/换批） |
| `group-compare` | 每组 N / avg / stdev | 设备间、程序间对比 |
| `distinct` | 取值 + 次数 | 枚举解码，防止把 2 当成「有」 |
| `rowcount` | 行数 + 时间覆盖 | **先确认有没有数据** |

## 三条硬约束

1. **事件表必须带时间窗**。`Pack_GlueData`、`Pack_RouteProcessParameter` 这类表
   动辄百万行，缺 `--from/--to` 会全表扫描，把在线业务的 IO 抢光。
2. **日志表不加 `IsDeleted`**。`LOG_*`、`Module_Mes*`、`mes_upload_log*` 没有软删
   列，硬加会直接报 `Invalid column name`（`is_log_table()` 已自动判断）。
3. **`Result` 类列的语义先验证**。本库不同工站 `1/2` 与 `OK/NG` 写法不统一，
   先 `metric distinct` 看实际取值再写判定条件。

## 与其它元技能的衔接

```text
需求
 └─ sql-forge  metric/catalog      产出「列名校验过」的 SQL
     ├─ db-read   run              直接跑，看前 N 行
     └─ csv-export export          落 data/exports/<时间戳>/x.csv（含 .meta.json）
         └─ analysis-codegen run   按列画像生成并执行分析脚本（分布/Cpk/Pareto）
```

> 三者共享 `skills/_shared/dbkit.py`：同一个只读守卫、同一套导出目录、同一种
> 降级话术（「工具问题，不是数据问题」）。

## 异常处置（遇见异常怎么办）

> 可执行版本：`python skills/fmg-mes-sql-forge/scripts/sql_forge.py triage [--issue 关键词]`

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 生成的 SQL 含写操作 / 无时间窗扫全表 / 结论建立在错列上 | 立即 | 数据管理员 + 工艺 |
| 重要 | 列名存在但语义待确认（如同名列在多张表含义不同） | 24 小时内 | 数据管理员 |
| 提示 | 守卫提示（`SELECT *`、缺 TOP）且不影响本次取数 | 记入周报 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 表名 / 列名写错 | `build`/`metric` 报「未知表」或「没有列」并列出真实列名 | 阻断 | 按真实列名重跑；禁止改脚本跳过校验 | 数据管理员 | 立即 |
| 表名不在字典 | 报「未知表」 | 阻断 | `mes.py search` 查正确表名；确认不是已弃用表 | 数据管理员 | 立即 |
| 时间窗缺失导致全表扫描 | `metric` 未给 `--from/--to` 且表是事件表 | 阻断 | 补 `--from/--to`；无法确定窗口时先 `rowcount` 看数据覆盖 | 数据管理员 | 立即 |
| 生成的 SQL 被守卫拒绝 | `lint` 输出「级别 = 阻断」 | 提示 | 改写为单条 SELECT/WITH；不要拆分多语句执行 | 数据管理员 | 记入周报 |
| 问句反查选错表 | `from-question` 首位与业务常识不符 | 提示 | 只把结果当**候选**；执行前 `mes.py cols <表>` 核对 | 数据管理员 | 记入周报 |
| 枚举语义不明 | `distinct` 输出取值与注释不一致 | 重要 | 以实际取值 + 工艺卡双向确认，别按 1=OK 硬套 | 工艺 + 数据管理员 | 24 小时内 |
| 日志表被加了 IsDeleted 过滤 | `build` 输出里带 `IsDeleted` 而表是 `LOG_*` | 提示 | 日志表没有该列；用 `--no-soft-delete` 重新生成 | 数据管理员 | 记入周报 |

### 处置原则

1) **先定性**：列名/表名类问题一律按阻断处理 —— 错列出的数字比没有数字更危险。
2) **再止损**：发现 SQL 有问题，先停掉正在跑的长查询，避免拖垮在线库。
3) **后固化**：把本次踩到的口径（时间列、枚举语义、软删例外）补进对应业务技能
   的 SKILL.md，避免同一个坑踩第二次。

### 脚本失败怎么办

> 脚本跑不动属于**工具问题**，不要当成数据问题下结论。

| 现象 | 退出码 | 判定 | 处置 |
|---|---|---|---|
| `错误：<表> 没有列 X；实际列：…` | 2 | 列名写错 | 用提示里的真实列名重跑；先 `mes.py cols <表>` |
| `无法连接数据库：pyodbc/pymssql 均不可用` / 其他连接错误 | 0 | 环境缺驱动或连不上（**工具问题，不是数据问题**） | `pip install -r requirements.txt`；`curl '/health?deep=1'` 确认后重跑 |
| 结果里出现 `MOCK-CODE-*` | 0 | 连到了镜像 / 假数据库 | 只能验证链路，禁止当业务结论；换真实数据源 |
| `错误：字典中不存在表 X` | 2 | 表名写错 / 已弃用 | `python skills/fmg-mes-dict/scripts/mes.py search 关键词` |
| `错误：未知模板 …` | 2 | 模板名拼错 | 先跑 `catalog` 看可用模板 |
| `错误：找不到时间列，请显式给 --date-col` | 2 | 该表没有 `*Time` 列 | 显式 `--date-col`，或确认这张表本来就没有时间维度 |
| `## 生成的 SQL 未通过守卫` | 2 | 拼出的语句违反只读约束 | 按提示改写；不要把多条语句用分号连起来 |
| 输出只有表头没有行 | 0 | 时间窗内无数据，或筛选过严 | 先放宽时间窗；再 `rowcount` 确认有没有数据 |
| `技能执行超时` | timeout | 样本量过大 | 加 `--top 1000` 抽样定位，再按天分批 |

> 拿不准就先空参数跑一次，看「## 子命令」里有哪些能力。
