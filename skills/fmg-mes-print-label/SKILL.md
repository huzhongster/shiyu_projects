---
name: fmg-mes-print-label
description: 诊断标签打印链路（Print_Template → TemplateDraft → TemplateVersion → Job → JobReceipt → Printer），排查打印失败、内容错版、版本错配、幂等冲突、打印机离线与队列积压，并校验数据源契约（Print_DataSource）与模板字段是否匹配。当出现"标签打不出来""打印的是老版本""字段是空的"时使用。
entry: scripts/print_label.py
agent_created: true
---

> **可执行脚本**：`python skills/fmg-mes-print-label/scripts/print_label.py`。不带参数运行会打印「能力 / 子命令 / 依赖表」总览；`chain` 直接给出链路图与五步排查。

# 标签模板 / 打印任务 / 打印机诊断

## 打印链路的 9 张表

```
Print_Template          模板主表（template_code / category_code / paper_size / dpi 由 Printer 决定）
  ├─ Print_TemplateDraft     草稿（可编辑 document_json，保存不影响已发布）
  └─ Print_TemplateVersion   发布版本（冻结 document_json，打印任务引用它）
Print_DataSource        数据源契约（schema_json / sample_json / rules_json）
Print_LabelAsset        图片素材（content 是 PNG 原始字节，sha256 去重）
Print_Printer           本机队列（printer_code / device_key / driver_name / dpi / enabled / available）
Print_Job               打印任务（document_json + data_json + payload 冻结快照 + idempotency_key）
Print_JobReceipt        任务事件（开始输出/成功/失败 + error_code）
Print_MigrationHistory  结构迁移记录（local-drivers-v1 用于避免重启清空）
```

**关键设计**：`Print_Job` 冻结了当时的数据、模板版本、DPI、图片。所以**打印内容错版不是"现在模板不对"，而是当时引用的 `template_version_id` 就是错的**。查错版一定查 `Print_Job`，不能看 `Print_Template` 当前状态。

## 打印失败排查（四步）

```sql
-- 1) 任务状态分布（近 3 天）
SELECT status, COUNT(*) AS 任务数, MIN(created_at) AS 首次, MAX(created_at) AS 末次
FROM Print_Job
WHERE created_at >= DATEADD(DAY, -3, GETDATE())
GROUP BY status ORDER BY 任务数 DESC;
```

```sql
-- 2) 失败原因 TOP
SELECT error_code, LEFT(error_message, 200) AS 错误, COUNT(*) AS 次数
FROM Print_Job
WHERE status <> 1 AND created_at >= DATEADD(DAY, -7, GETDATE())
GROUP BY error_code, LEFT(error_message, 200)
ORDER BY 次数 DESC;
```

```sql
-- 3) 卡在派发中（有 attempt 无 receipt）
SELECT j.id, j.scenario_code, j.workstation_code, j.printer_id, j.dispatch_attempts,
       j.lease_owner, j.lease_expires_at, j.last_error_code, j.created_at
FROM Print_Job j
WHERE j.status NOT IN (1, 9)
  AND NOT EXISTS (SELECT 1 FROM Print_JobReceipt r WHERE r.job_id = j.id AND r.status = 1)
  AND j.created_at >= DATEADD(DAY, -1, GETDATE())
ORDER BY j.dispatch_attempts DESC;
```

```sql
-- 4) 打印机可用性
SELECT printer_code, printer_name, driver_name, device_key, dpi, enabled, available
FROM Print_Printer
WHERE deleted_at IS NULL
ORDER BY available, printer_code;
```

`available = 0` 但任务仍在派发给它 → 派发器没读到可用性变更，需重启服务或修队列。

## 幂等冲突（同一业务重复提交）

`idempotency_key` + `request_hash` 用于去重。出现"同一包打了两次"：

```sql
SELECT idempotency_key, COUNT(*) AS 次数,
       COUNT(DISTINCT request_hash) AS 不同内容数,
       MIN(created_at) AS 首次, MAX(created_at) AS 末次
FROM Print_Job
WHERE created_at >= DATEADD(DAY, -7, GETDATE())
GROUP BY idempotency_key
HAVING COUNT(*) > 1
ORDER BY 次数 DESC;
```

- `不同内容数 = 1` 且多次 = 幂等键失效（同一请求重复落库）。
- `不同内容数 > 1` = 业务侧两次提交内容不同，属于**该打两次**（如补打），看 `source_job_id` 是否有值区分。

## 版本错配

```sql
SELECT j.template_id, j.template_version_id, t.current_published_version_id,
       COUNT(*) AS 任务数
FROM Print_Job j
JOIN Print_Template t ON t.id = j.template_id
WHERE j.created_at >= DATEADD(DAY, -30, GETDATE())
GROUP BY j.template_id, j.template_version_id, t.current_published_version_id
HAVING j.template_version_id <> t.current_published_version_id
ORDER BY 任务数 DESC;
```

这是**正常现象**（历史任务引用旧版本），只有新任务仍引用旧版本才是问题：

```sql
-- 发布新版本之后仍在用旧版本的任务
SELECT j.id, j.created_at, j.template_version_id, v.version_no, v.published_at
FROM Print_Job j
JOIN Print_TemplateVersion v ON v.id = j.template_version_id
WHERE j.created_at > DATEADD(HOUR, 1, v.published_at)
  AND j.template_version_id <> (SELECT current_published_version_id FROM Print_Template WHERE id = j.template_id)
  AND j.created_at >= DATEADD(DAY, -7, GETDATE());
```

## 字段为空 = 数据源契约不匹配

```sql
-- 模板引用的数据源契约 vs 任务实际数据
SELECT t.template_code, d.source_code, d.source_version,
       LEN(d.schema_json) AS schema长度, LEN(d.sample_json) AS 样例长度
FROM Print_Template t
LEFT JOIN Print_DataSource d ON d.source_code = (
    SELECT TOP 1 data_source_code FROM Print_TemplateDraft WHERE template_id = t.id
)
WHERE t.deleted_at IS NULL;
```

`Print_Job.data_json` 是实际传入数据。取一条比对键名：

```sql
SELECT TOP 5 id, template_id,
       LEFT(document_json, 1000) AS 设计文档,
       LEFT(data_json, 1000) AS 实际数据
FROM Print_Job
WHERE created_at >= DATEADD(DAY, -1, GETDATE())
ORDER BY created_at DESC;
```

设计文档里绑的字段名在 `data_json` 里不存在 → 标签空白。常见原因是业务侧改了 DTO 字段名而契约没升版本。

## 打印机 DPI 与纸张

`Print_Printer.dpi` 与 `Print_Template.paper_size` 必须匹配，否则内容缩放错位。`Print_Job.render_mode` 决定渲染通道（图片/指令流），不同通道对 DPI 敏感度不同。

```sql
SELECT t.template_code, t.paper_size, p.printer_code, p.dpi, COUNT(j.id) AS 任务数
FROM Print_Job j
JOIN Print_Template t ON t.id = j.template_id
JOIN Print_Printer p ON p.id = j.printer_id
WHERE j.created_at >= DATEADD(DAY, -30, GETDATE())
GROUP BY t.template_code, t.paper_size, p.printer_code, p.dpi
ORDER BY 任务数 DESC;
```

## 异常处置（遇见数据异常怎么办）

> 可执行版本：`python skills/fmg-mes-print-label/scripts/print_label.py triage [--issue 关键词]`（输出与本节一致）。

### 三级判定

| 级别 | 含义 | 时限 | 上报对象 |
|---|---|---|---|
| 阻断 | 停线 / 停发货 / 追溯断链，继续生产会造成不可逆损失 | 立即（30 分钟内到场） | 质量 + 工艺 + IT |
| 重要 | 结论可能被推翻，或 24 小时内会影响交付 | 24 小时内闭环 | 工艺工程师（主责）+ 数据管理员 |
| 提示 | 单点 / 少量 / 可观察，不影响交付 | 记入周报，持续观察 | 数据管理员 |

### 本技能异常清单

| 异常 | 判定依据 | 严重度 | 处置 | 责任角色 | 时限 |
|---|---|---|---|---|---|
| 打印链路断点 | `chain` 显示某环节无响应 | 阻断 | 出货暂停：打不出标签就无法发货，按链路逐段排查（模板 → 数据 → 打印机） | IT | 立即 |
| 幂等键冲突（同包重复打印不同内容） | `version` 命中同包多版本 | 阻断 | 追溯风险：锁定包码，确认哪一版为有效标签，其余作废并留证 | IT + 质量 | 立即 |
| 模板版本漂移 | `fields` / `version` 版本号 ≠ 字典登记 | 重要 | 同步版本并记录变更原因，避免旧模板打出旧口径 | 数据管理员 | 24 小时内 |
| 标签字段为空 | `check` 命中必填字段空值 | 重要 | 补采数据源；补不了就停该批次打印，不要打空字段标签 | 工艺 | 24 小时内 |
| 纸张 DPI / 尺寸不匹配 | `printer` 命中模板尺寸与打印机不符 | 提示 | 调模板尺寸或换打印机配置，先试样一张再批量 | IT | 记入周报 |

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

> 本技能另有专项排查：见上文「打印失败排查（四步）」，两者结论冲突时以本节分级为准。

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

1. 失败分类表（打印机离线 / 驱动错误 / 模板缺失 / 数据缺字段 / 幂等冲突）。
2. 每个分类一条可复现 SQL + 处置动作。
3. 若涉及错版，明确写出「错在引用版本」而不是「当前模板错」。

## 输出规范

- 结论先行：先给 3~5 条判断，再给证据 SQL 与明细。
- 表格化：明细用 Markdown 表，字段名保留数据库原名（便于回查）。
- 每条 SQL 标注**口径**（时间范围、过滤条件、表关联方式），便于复核。
- 涉及猜测的地方显式标注「推断」，不要把推断写成事实。

