---
name: fmg-mes-permission
description: 解读 SYS_System / SYS_Menu / SYS_MenuButton / SYS_Button / SYS_Role / SYS_RoleMenu / SYS_RoleUsers / SYS_Employee / SYS_OU / SYS_Position，生成角色-菜单-按钮权限矩阵，排查"菜单看不到""按钮没权限""用户查不到角色"，并输出前端路由表与按钮码清单。当需要配置权限、迁移角色、或排查权限相关问题时使用。
entry: scripts/permission.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-permission/scripts/permission.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；无 CSV/DB 时用 `sql` 子命令拿可直接执行的 SELECT。

# 权限体系解读（菜单 / 按钮 / 角色 / 组织 / 员工）

## 权限模型（6 层）

```
SYS_System            系统（多系统共用一套库时用 SystemID 隔离）
  └─ SYS_Menu         菜单/路由（RouterPath + RouterComponent + RouterName）
       ├─ SYS_MenuButton   菜单下按钮（MenuID + Code，Code 即权限点）
       └─ SYS_Button       全局按钮字典（Name/Code/Sort，与 MenuButton 是字典 vs 实例关系）
SYS_Role              角色（GroupID 分组、Level 层级）
  └─ SYS_RoleMenu     角色 × 菜单（MenuButtonCodes 存该角色在该菜单下可用的按钮码，逗号分隔）
       └─ SYS_RoleUsers  角色 × 用户（UserID）
SYS_Employee          员工（EmpCode / UserID / DepartmentID / DepartmentName / Status）
SYS_OU                组织架构（FirstID / ParentID / Name / Type / LevelCode）
SYS_Position          职位
```

**关键点**：`SYS_RoleMenu.MenuButtonCodes` 是**逗号分隔的字符串**，不是关联表。所以按钮级权限无法用 JOIN 查，必须用 `LIKE` 或拆字符串——这是本库权限查询最大的坑。

```sql
-- 某角色在某菜单下有哪些按钮（字符串包含判断，注意加逗号防误匹配）
SELECT rm.RoleID, r.Name AS 角色, m.MenuName, rm.MenuButtonCodes
FROM SYS_RoleMenu rm
JOIN SYS_Role r ON r.Id = rm.RoleID
JOIN SYS_Menu m ON m.Id = rm.MenuID
WHERE ',' + REPLACE(rm.MenuButtonCodes, ' ', '') + ',' LIKE '%,' + @buttonCode + ',%';
```

必须 `',' + codes + ','` 再 `LIKE '%,xxx,%'`，否则 `ADD` 会匹配到 `ADMIN`。

## 权限矩阵

```sql
SELECT r.Name AS 角色, s.Name AS 系统, m.MenuName, m.RouterPath,
       rm.MenuButtonCodes AS 按钮码
FROM SYS_RoleMenu rm
JOIN SYS_Role r ON r.Id = rm.RoleID
LEFT JOIN SYS_Menu m ON m.Id = rm.MenuID
LEFT JOIN SYS_System s ON s.Id = rm.SystemID
WHERE r.Status = 1
ORDER BY r.Name, m.Sort;
```

输出成「角色 × 菜单」矩阵，按钮码展开成多列。

## 排查：菜单看不到

按顺序四步：

```sql
DECLARE @user nvarchar(50) = N'E1001';

-- 1) 用户是否存在且启用
SELECT Id, EmpCode, EmpName, UserID, DepartmentID, Status
FROM SYS_Employee WHERE EmpCode = @user OR UserID = @user;

-- 2) 用户有哪些角色
SELECT ru.UserID, r.Id AS RoleID, r.Name AS 角色, r.Status
FROM SYS_RoleUsers ru JOIN SYS_Role r ON r.Id = ru.RoleID
WHERE ru.UserID = (SELECT UserID FROM SYS_Employee WHERE EmpCode = @user);

-- 3) 角色挂了哪些菜单
SELECT rm.RoleID, m.MenuName, m.RouterPath, m.Status AS 菜单状态, m.IsSidebar
FROM SYS_RoleMenu rm
JOIN SYS_Menu m ON m.Id = rm.MenuID
WHERE rm.RoleID IN (SELECT RoleID FROM SYS_RoleUsers
                    WHERE UserID = (SELECT UserID FROM SYS_Employee WHERE EmpCode = @user));

-- 4) 菜单本身是否被禁用或不进侧边栏
SELECT MenuName, RouterPath, RouterComponent, Status, IsSidebar, ParentID, Sort
FROM SYS_Menu WHERE Status <> 1 OR IsSidebar = 0;
```

四种常见原因：① 用户没挂角色；② 角色 `Status <> 1`；③ 菜单 `Status <> 1`；④ 菜单 `IsSidebar = 0`（只能通过路由跳，不在左侧）。

## 生成前端路由表

```sql
SELECT m.Id, m.MenuName, m.ParentID, m.ParentName,
       m.RouterName, m.RouterPath, m.RouterComponent, m.RouterRedirect,
       m.MenuIcon, m.Sort, m.IsSidebar
FROM SYS_Menu m
WHERE m.Status = 1 AND m.SystemID = (SELECT TOP 1 Id FROM SYS_System ORDER BY Sort)
ORDER BY m.ParentID, m.Sort;
```

再按 `ParentID` 递归转成树。`RouterComponent` 是前端组件路径（如 `system/menu/index`），`RouterName` 必须全局唯一（Vue Router 会报重复 name）。

```sql
-- RouterName 重复检查
SELECT RouterName, COUNT(*) FROM SYS_Menu
WHERE RouterName IS NOT NULL AND RouterName <> ''
GROUP BY RouterName HAVING COUNT(*) > 1;
```

## 按钮码清单（给前端做 v-permission）

```sql
SELECT m.MenuName, mb.Name AS 按钮名, mb.Code AS 权限码, mb.Sort
FROM SYS_MenuButton mb
JOIN SYS_Menu m ON m.Id = mb.MenuID
ORDER BY m.Sort, mb.Sort;
```

```sql
-- 按钮码在全库是否唯一（不唯一则前端 v-permission 会误放行）
SELECT Code, COUNT(*) AS 出现次数 FROM SYS_MenuButton
GROUP BY Code HAVING COUNT(*) > 1;
```

## 员工与组织

```sql
SELECT e.EmpCode, e.EmpName, e.DepartmentID, e.DepartmentName, e.Status,
       o.Name AS 组织名, o.LevelCode, p.Name AS 职位
FROM SYS_Employee e
LEFT JOIN SYS_OU o ON o.Id = e.DepartmentID
LEFT JOIN SYS_Position p ON p.Id = e.PositionID   -- 若 SYS_Employee 无 PositionID 列则去掉此行
WHERE e.Status = 1
ORDER BY o.LevelCode, e.EmpCode;
```

`SYS_Employee` 没有 `PositionID` 列（只有 `DepartmentID`/`DepartmentName`），职位关联需先 `mes.py cols SYS_Employee` 确认，不要臆造。

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-permission/scripts/permission.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 菜单看不到 | `hidden --user` 命中或 `matrix` 显示无权限 | 重要 | 1) 查角色-菜单映射；2) 检查父级是否被隐藏；3) 三者缺一都会看不到 | IT | 24 小时内 |
| 按钮无权限 | `matrix` 有页面权限但无按钮编码 | 重要 | 补按钮权限编码并重新登录生效 | IT | 24 小时内 |
| RouterName 重复 | `routes` 输出重复 RouterName | 重要 | 重命名（前端路由与后端编码要同步改），否则跳转错页 | IT | 24 小时内 |
| 父级隐藏导致子级不可见 | `codes` 中父节点 Marked=隐藏 | 提示 | 沿权限链向上逐级确认，只改子节点无效 | IT | 记入周报 |
| 权限编码含空格 / 全角字符 | `codes` 里编码前后有空白 | 提示 | 清洗编码，同步更新已分配的角色数据 | 数据管理员 | 记入周报 |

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

> 本技能另有专项排查：见上文「排查：菜单看不到」，两者结论冲突时以本节分级为准。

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

1. 权限矩阵（角色 × 菜单 × 按钮码）。
2. 权限异常清单（无角色用户 / 禁用角色仍挂菜单 / 按钮码重复 / RouterName 重复）。
3. 前端路由树与按钮码字典。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

