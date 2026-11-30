---
name: fmg-mes-ocv-recipe
description: 解释 Module_OcvRecipe 的电压判定配方（基准下限、衰减系数、衰减起止天数、二次压差、HSD 自放电使能与系数、内阻限）与 Module_OcvHsdRule 的季节×天数档分档上限，校验配方是否存在区间重叠、缺档、参数矛盾，并把实测 OCV 数据代入配方复算判定是否一致。当客户问"这颗电芯为什么判这个档"或需要审配方合理性时使用。
entry: scripts/ocv_recipe.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-ocv-recipe/scripts/ocv_recipe.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；无 CSV/DB 时用 `sql` 子命令拿可直接执行的 SELECT。

# OCV 配方与 HSD 自放电分档规则解读 / 校验

## 配方字段怎么读

`Module_OcvRecipe`（一条 = 一个 `recipe_code` 的判定规则）：

| 字段 | 含义 | 用法 |
|---|---|---|
| `voltage_upper_mv` | 电压上限（mV） | 超过即 NG |
| `voltage_lower_base_mv` | 电压下限基准 | 第 0 天的下限 |
| `lower_decay_coeff` | 下限衰减系数 | 随存放天数线性/指数下调，防止"存久了电压自然降"被误判 |
| `voltage_lower_min_mv` | 下限地板 | 衰减到底不得低于此值 |
| `decay_start_day` / `decay_end_day` | 衰减起止天数 | 区间外不衰减 |
| `max_interval_days` | 最大允许间隔天数 | 超过则不能与上次 OCV 比较（HSD 失效） |
| `secondary_lower_mv` / `secondary_upper_mv` | 二次压差上下限 | 两次 OCV 的差值判定 |
| `hsd_enabled` / `hsd_time_base` / `hsd_coefficient` / `hsd_lower_pct` / `hsd_upper_pct` | 自放电判定 | K 值型判定，见下 |
| `ir_enabled` / `ir_lower_mo` / `ir_upper_mo` | 内阻判定（mΩ） | 使能后按上下限判 |
| `rule_group` | 规则组 | 同组配方互斥，不可重叠 |

`Module_OcvHsdRule`（一条 = 一个季节 × 天数档）：
`recipe_code`、`season`、`day_begin`/`day_begin_inclusive`、`day_end`/`day_end_inclusive`、`hsd_upper_pct`。

## 判定逻辑还原（按库里的字段推）

```
一次判定：voltage_lower_base_mv ≤ V ≤ voltage_upper_mv
         其中下限随天数衰减：lower(d) = max(voltage_lower_base_mv - coeff×(d - decay_start_day), voltage_lower_min_mv)
         d = 当前测试距基准日的天数，d 限定在 [decay_start_day, decay_end_day]
二次判定：secondary_lower_mv ≤ (V1 - V2) ≤ secondary_upper_mv
HSD 判定：hsd_enabled=1 时，按 days 命中 Module_OcvHsdRule 的天数档取 hsd_upper_pct，
         自放电率 = (V1 - V2)/days，与 [hsd_lower_pct, hsd_upper_pct] 比较
内阻判定：ir_enabled=1 时 ir_lower_mo ≤ IR ≤ ir_upper_mo
最终结果：上述任一项 NG 则 final_judge_result = NG，voltage_ng_reason 记首个失败原因
```

**这是根据字段语义还原的逻辑，不是代码反编译结果**。要 100% 确认，拿 3~5 条实测记录（`Module_CellOcvTestData`）用 `voltage_result`/`hsd_result`/`ir_result`/`final_judge_result` 反推验证，对不上就以代码为准并修正本文档。

## 校验 1：天数档重叠 / 断档

```sql
SELECT recipe_code, season, day_begin, day_end, hsd_upper_pct
FROM Module_OcvHsdRule
ORDER BY recipe_code, season, day_begin;
```

用脚本判重叠更稳（SQL 自连接写法啰嗦）：

```sql
SELECT a.recipe_code, a.season, a.day_begin AS a起, a.day_end AS a止,
       b.day_begin AS b起, b.day_end AS b止
FROM Module_OcvHsdRule a
JOIN Module_OcvHsdRule b
  ON a.recipe_code = b.recipe_code AND a.season = b.season AND a.id < b.id
 AND a.day_begin <= b.day_end AND b.day_begin <= a.day_end;   -- 区间相交
```

有结果 = 同一季节天数档重叠，实际取值取决于查询排序，属隐患。

## 校验 2：配方参数自相矛盾

```sql
SELECT recipe_code, recipe_name, rule_group,
       voltage_lower_base_mv, voltage_lower_min_mv, voltage_upper_mv,
       lower_decay_coeff, decay_start_day, decay_end_day,
       secondary_lower_mv, secondary_upper_mv, hsd_lower_pct, hsd_upper_pct,
       ir_lower_mo, ir_upper_mo
FROM Module_OcvRecipe
WHERE voltage_lower_min_mv > voltage_lower_base_mv      -- 地板高于基准
   OR voltage_lower_base_mv >= voltage_upper_mv         -- 下限≥上限
   OR decay_end_day < decay_start_day                    -- 衰减区间倒挂
   OR secondary_lower_mv > secondary_upper_mv            -- 压差倒挂
   OR hsd_lower_pct > hsd_upper_pct                      -- 自放电区间倒挂
   OR (ir_enabled = 1 AND ir_lower_mo > ir_upper_mo)     -- 内阻倒挂
   OR (hsd_enabled = 1 AND NOT EXISTS (SELECT 1 FROM Module_OcvHsdRule h WHERE h.recipe_code = Module_OcvRecipe.recipe_code));
```

## 校验 3：实测与复算不一致

把测试数据导出后按配方复算，找出"配方判 OK 但系统判 NG"的记录（说明现场用的是旧配方或人工改判）：

```sql
SELECT c.cell_barcode, c.voltage, c.recipe_code,
       r.voltage_lower_base_mv, r.voltage_upper_mv,
       c.voltage_result, c.hsd_result, c.ir_result, c.final_judge_result,
       c.voltage_ng_reason, c.calc_time
FROM Module_CellOcvTestData c
LEFT JOIN Module_OcvRecipe r ON r.recipe_code = c.recipe_code
WHERE c.calc_time >= '2026-10-01'
  AND c.voltage_result = 1
  AND (c.voltage < r.voltage_lower_base_mv OR c.voltage > r.voltage_upper_mv)
ORDER BY c.calc_time DESC;
```

（这条只验"电压静态上下限"，衰减版需要按 `calc_time` 算天数，建议导出 CSV 用脚本算，库里写窗口函数会很长。）

## 校验 4：配方版本与生产不一致

`Module_CellOcvTestData.recipe_code` 记录了实际使用的配方。若同一批次出现多个 `recipe_code`，说明中途换过配方：

```sql
SELECT CAST(calc_time AS date) AS 日期, recipe_code, COUNT(*) AS 次数,
       SUM(CASE WHEN final_judge_result = 2 THEN 1 ELSE 0 END) AS NG
FROM Module_CellOcvTestData
WHERE calc_time >= '2026-10-01'
GROUP BY CAST(calc_time AS date), recipe_code
ORDER BY 日期, recipe_code;
```

换配方当天 NG 率跳变 = 配方差异导致，不是电芯质量变化。**做趋势分析必须先按配方分组**。

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-ocv-recipe/scripts/ocv_recipe.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 天数档重叠 | `validate` 报重叠区间（退出码 1） | 阻断 | 1) 立即停用该配方版本；2) 修重叠区间后重新校验；3) 已用该配方判定的批次要复算 | 工艺 | 立即 |
| 天数档断档 | `validate` 报存在未覆盖的天数 | 重要 | 补区间；断档期内的包按「无配方」处理，不得默认沿用上一档 | 工艺 | 24 小时内 |
| 配方自相矛盾（上下限倒挂） | `validate` 报 LSL > USL | 阻断 | 停用并按工艺卡修正，倒挂配方会把好包判 NG、坏包判 OK | 工艺 | 立即 |
| 实测与复算不一致 | `replay` 偏差超过容差 | 重要 | 1) 核电压表精度与采集时间；2) 确认配方版本是否与产线一致 | 设备 + 工艺 | 24 小时内 |
| 配方版本漂移 | 现行版本号 ≠ 字典登记版本 | 提示 | 同步版本号，并在交接班记录里注明变更 | 数据管理员 | 记入周报 |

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

1. 配方参数表（一行一个 recipe_code，倒挂项标红）。
2. HSD 天数档矩阵（季节 × 天数档），重叠/断档标出。
3. 换配方时间点清单（哪几天 NG 率不可与前后比较）。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

