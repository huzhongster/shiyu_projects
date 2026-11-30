---
name: fmg-mes-scaffold
description: 依据字典一次性生成可落地的代码骨架：C#/TS/Python/Java 实体类、带分页与软删除的仓储 SQL、REST 控制器、Vue3 表单（自动把列注释里的枚举 1:入站 2:出站 转成下拉框、按类型选控件、按长度设 maxlength）。当需要为新表快速搭后端接口或制作维护界面时使用。
entry: scripts/scaffold.py
agent_created: true
---

# 从表结构生成 CRUD 脚手架（实体/仓储/接口/表单）

## 为什么不能手写

本库 92 张表、平均 20 列、列名大小写混杂（`createrID` / `CreaterID` / `id` / `ID`）、枚举藏在列注释里。手写实体必错几处，且每张表重复劳动。用脚本从字典生成，**列名 100% 对齐**。

## 命令

```bash
PY=python3
SC=skills/fmg-mes-scaffold/scripts/scaffold.py

$PY $SC Pack_BatteryScrew                      # 全量：实体+仓储+控制器+表单
$PY $SC Pack_BatteryScrew --part entity --lang ts
$PY $SC Pack_BatteryScrew --part form
$PY $SC Pack_BatteryScrew --part repo
```

## 生成的产物

**实体**（`--lang csharp|ts|python|java`）：字段名原样保留、注释带上、可空性映射到可空类型（C# 用 `?`，TS 用 `?`）。

**仓储 SQL**：`GetByKey` / `Paged` / `Insert` / `Update` / `SoftDelete` 五段，其中：
- 分页用 `OFFSET/FETCH`（SQL Server 2012+）。
- 软删除固定 `UPDATE ... SET IsDeleted = 1, ModifyTime = GETDATE()`，**不物理删除**。
- 注释里预置了可选过滤字段（所有 `*Code` 列），提示按需启用。

**控制器**：`GET/{id}`、`GET` 分页、`POST`、`PUT`、`DELETE`（逻辑删），路由按表名转小写斜杠（`Pack_BatteryScrew` → `api/pack/batteryscrew`）。

**Vue3 表单**：
- 列注释含 `1:xxx 2:yyy` → 自动生成 `<select>`。
- `bit` → checkbox；`datetime` → datetime-local；数值类型 → number；`text/ntext` → textarea。
- 长度 < 4000 自动加 `maxlength`。
- 自动跳过审计列（`Id`/`IsDeleted`/创建人/时间）。

## 生成后必须人工补的三处

1. **业务校验**：脚本不知道怎么判"扭矩必须落在限值内""条码不能重复"。
2. **关联下拉**：`BatteryPackCode` 应做成搜索选择，不是纯文本框。
3. **权限**：接口要挂角色/按钮权限（见 `fmg-mes-permission`），脚本不生成授权逻辑。

## 命名冲突提醒

`Pack_BatteryPackInfo` 这样的表名直接做类名可读性差但**可追溯性最好**（一比一对应）。若坚持改成 `BatteryPack`，务必在类上注释 `/// 对应表 dbo.Pack_BatteryPackInfo`，否则三个月后没人知道它对应哪张表。

## 分页接口的默认参数

```csharp
public class QueryParam
{
    public int Page { get; set; } = 1;
    public int Size { get; set; } = 50;          // 默认 50，上限 500
    public string Keyword { get; set; }          // 作用于业务键列
    public DateTime? From { get; set; }
    public DateTime? To { get; set; }
}
```

`Size` 必须设上限——`TestDetail` 是 2GB 的 text，一次拉 5000 行会打爆内存。

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-scaffold/scripts/scaffold.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 表名不存在 | 运行提示字典中无此表 | 重要 | `python skills/fmg-mes-dict/scripts/mes.py search 关键词` 找正确表名后重跑 | 开发 | 24 小时内 |
| 生成的实体类缺字段 | 实体字段比库里少 | 提示 | 字典未同步：重新生成 data_dict.json 后再生成脚手架 | IT | 记入周报 |
| 生成内容混在一起无法直接用 | 输出里同时有实体 / 仓储 / 表单 | 提示 | 用 `--part entity`（或 repo/controller/form）分开生成 | 开发 | 当场处理 |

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

生成的代码按文件分块输出（实体 / 仓储 / 控制器 / 表单），每块标明对应表与列数；末尾列出"需要人工补的业务逻辑"清单。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

