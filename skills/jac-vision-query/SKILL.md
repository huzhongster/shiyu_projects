---
name: jac-vision-query
description: 江淮涂装视觉检测历史的只读查询。覆盖视觉任务任务状态与累计检测量/OK/NG/失败/NG 率统计（jac_vision_task）、单任务图片明细与图片级状态/判定/标签/置信度查询（jac_vision_image）、跨任务图片筛选（按 task_id/image_id/文件名/状态/OK|NG/标签/最低分/时间区间）、正常与异常样本库分页、标签与批次分布、软删除过滤（jac_vision_sample）、近 N 天趋势、字典与口径自检。不触发检测、不上传/删除样本、不导出文件、不读取图片二进制与 blob 表，不返回标注框全文（除非显式 --with-boxes/--with-annotation 且截断）。
license: internal-poc
compatibility: 只读。需要 MySQL 8.0 或 GaussDB M 兼容库的归档库 jac_paint_agent.jac_vision_task / jac_vision_image / jac_vision_sample；SQL 仅使用 %s 占位与两栈公共函数 DATE()；禁止读取 jac_vision_blob；不调用视觉模型或图片导出接口
allowed-tools: run_skill
metadata:
  domain: jac-paint-shop
  store: archive-mysql
  version: "1.0"
  owner: jac-poc
---

# jac-vision-query

回答关于**涂装视觉检测历史**的问题：有多少任务、多少张图、OK/NG 多少、NG 率多少、
标签分布如何、按时间区间和条件怎么查、样本库里正常/异常样本各有多少。

本技能只读 `jac_paint_agent` 的三张表：`jac_vision_task`、`jac_vision_image`、
`jac_vision_sample`。**不读 `jac_vision_blob`**，不返回图片二进制，不生成导出文件。

## 一、数据事实与口径铁律

### 时间字段

三张表都用 `created_at` 做时间筛选（任务创建 / 图片创建 / 样本入库）。
`--days` 表示最近 N 天（基于当前时间向前推，与 `--start/--end` 互斥，显式
`--start/--end` 优先）。

### 任务状态（`jac_vision_task.status`）

| value | 含义 |
|---|---|
| `queued` | 排队中 |
| `running` | 检测中 |
| `completed` | 已全部完成且无失败 |
| `partial` | 部分成功（有失败或取消） |
| `failed` | 任务失败 |
| `cancelled` | 已取消 |

任务累计字段：`total`（图片总数）、`done`（已处理）、`ok_count`、`ng_count`、
`failed_count`。

### 图片状态与判定（`jac_vision_image`）

- `status`：`queued` / `running` / `success` / `failed`
- `verdict`：仅在 `status='success'` 时有值，取 `OK` / `NG`
- `labels`：逗号分隔的标签文本（VARCHAR），**不是数组**；统计标签时按 CSV 拆开
- `boxes_json`：检测框 JSON 数组（大文本），默认不返回；`--with-boxes` 才返回且截断
- `max_score`：最高置信度（0~1），`box_count`：检测框数量

### 样本库（`jac_vision_sample`）

- `sample_type`：`normal`（正常样本）/ `abnormal`（异常样本）
- `is_deleted`：软删除标记（1 = 已删除），**默认过滤掉软删除样本**；
  需要包含用 `--include-deleted`，只看已删除用 `--deleted-only`
- `annotation_json`：标注 JSON，默认不返回；`--with-annotation` 才返回且截断
- 样本无图片 URL 读取（本技能不返回 `stored_path` / `annotation_path` / `imageUrl` 等内部路径）

### 口径铁律

1. **NG 率 = `ngCount / (okCount + ngCount)`**，分母**不包含失败图片**；
   分母为 0 时返回 0 且标注口径。回答时必须说清分母。
2. **任务表的 `ok_count / ng_count / failed_count` 是任务汇总快照**，
   与 `jac_vision_image` 明细按状态计数可能因任务进行中/重跑存在短暂差异；
   需要权威明细时用 `task --task-id` 或 `images --task-id`，`check` 会给出差异告警。
3. **标签是逗号分隔字符串**，按 CSV 拆分去空后统计，不能把整串当成一个标签。
4. **软删除样本默认不参与样本统计**；报数时需说明是否包含软删除。
5. **空结果返回 `ok:true` 与 0 值计数**，不报错、不臆造。
6. 默认**不返回 `boxes_json` / `annotation_json` 全文**，只在显式开关下截断返回。
7. 本技能不执行检测、不上传/修改/删除样本、不导出文件、不读取 `jac_vision_blob`。

## 二、子命令

| 子命令 | 作用 |
|---|---|
| `summary` | 任务状态计数、累计检测量/OK/NG/失败/NG 率、图片状态与判定分布、Top 标签（**默认入口**） |
| `tasks` | 视觉任务分页列表，支持状态/关键字/任务号/操作员/时间 |
| `task` | 单任务详情 + 图片列表（可按判定/状态再筛），默认不返回检测框 |
| `images` | 跨任务图片筛选分页：任务号、图片号、文件名、状态、判定、标签、最低置信度、时间 |
| `samples` | 样本库分页：类型、标签、关键字、批次、样本号、sha256、软删除选项 |
| `sample` | 单样本详情（标注摘要，可选 `--with-annotation` 截断返回） |
| `samples-summary` | 样本库分布：按类型计数、Top 标签、Top 批次、软删除数量 |
| `trend` | 按日任务创建量与图片 OK/NG/失败/NG 率，默认 14 天、上限 90 天 |
| `types` | 任务状态/图片状态/判定/样本类型/导出格式字典 + 库内实际 Top 标签 |
| `check` | 只读自检三张表、枚举异常值、任务汇总与图片明细差异告警 |

通用参数：`--json`、`--limit`、`--days`（来自公共父解析器）。
分页子命令另有 `--page`、`--page-size`（默认 20，最大 200）。
时间窗口参数：`--start`、`--end`。

```bash
cd skills/jac-vision-query/scripts
P=/root/anaconda3/bin/python

$P main.py summary --json
$P main.py summary --start 2026-12-01 --end 2026-12-16 --json
$P main.py tasks --status completed,partial --json
$P main.py task --task-id VT-20261215-0001 --json
$P main.py task --task-id VT-20261215-0001 --verdict NG --with-boxes --json
$P main.py images --verdict NG --min-score 0.8 --days 7 --json
$P main.py images --label 漏涂 --start 2026-12-01 --end 2026-12-16 --json
$P main.py samples --type abnormal --label 漏涂 --json
$P main.py samples --include-deleted --keyword 批次 --json
$P main.py sample --sample-id VS-20261215-0001 --json
$P main.py samples-summary --json
$P main.py trend --days 14 --json
$P main.py types --json
$P main.py check --json
```

## 三、典型问法

| 问法 | 子命令 |
|---|---|
| 视觉检测总共跑了多少任务、多少张图、多少 NG | `summary` |
| 某天到某天检测量 / NG 率 / 失败数 | `summary --start ... --end ...` |
| 任务列表 / 进行中的任务 | `tasks` / `tasks --status running` |
| 某个任务里哪些图 NG、置信度多少 | `task --task-id ... --verdict NG` |
| 找出近 7 天置信度高于 0.8 的所有 NG 图 | `images --verdict NG --min-score 0.8 --days 7` |
| 带“漏涂”标签的图片 / 样本 | `images --label 漏涂` / `samples --label 漏涂` |
| 异常样本有多少、Top 标签/批次 | `samples-summary --type abnormal`（`samples-summary` 支持 `--type`） |
| 近 14 天每日 OK/NG/NG 率 | `trend --days 14` |
| 状态/判定/样本类型有哪些取值 | `types` |

## 四、禁止事项

- **不许**触发检测任务、上传/修改/删除样本、导出文件或调用视觉模型。
- **不许**读取或输出 `jac_vision_blob` 的图片二进制、`stored_path` 等内部路径。
- **不许**把失败图片计入 NG 率分母。
- **不许**在未声明“是否包含软删除”时报告样本总数。
- **不许**默认返回 `boxes_json` 或 `annotation_json` 全文；需要时必须显式开关并说明已截断。
- **不许**把任务汇总计数与图片明细计数不一致时悄悄选一个，必须说明口径或提示用 `check`。
