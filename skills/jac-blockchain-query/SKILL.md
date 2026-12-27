---
name: jac-blockchain-query
description: 江淮涂装区块链存证台账的只读查询。覆盖 jac_evidence 台账的状态与数量统计（local_hash/pending/chained/failed/verified/mismatch）、存证类型分布（trace/spc/rca/rectify/supplier/inspect/ts/report）、上链模式分布、按登记时间/业务发生时间/上链时间做时间区间筛选、按 ref_id/summary/data_id/sha256 搜索台账、按 kind+ref_id 或台账主键查明细并复算本地哈希、近 N 天趋势、链配置脱敏摘要，以及只读口径自检。不执行提交存证、回链校验、补链等写操作，不返回 payload 全文与链凭证。
license: internal-poc
compatibility: 只读。需要 MySQL 8.0 或 GaussDB M 兼容库的归档库 jac_paint_agent.jac_evidence；SQL 仅使用 %s 占位与两栈公共函数 DATE()；不连接外部 BaaS，不写库，不调用 /api/v1/evidence 写接口
allowed-tools: run_skill
metadata:
  domain: jac-paint-shop
  store: archive-mysql
  version: "1.0"
  owner: jac-poc
---

# jac-blockchain-query

回答一个问题——**区块链存证台账里有什么、状态如何、数量/类型怎么分布、能不能按条件查到**。
本技能只读 `jac_paint_agent.jac_evidence`，不做任何提交、校验、补链或删除。

## 一、数据事实（已核实，不要重新猜）

台账表 **`jac_evidence`**，一行 = 一个被存证对象（`(kind, ref_id)` 唯一）。

| 字段 | 含义 |
|---|---|
| `kind` | 存证类型，见下表 |
| `ref_id` | 被存证对象业务 ID（如整改单号、SPC 记录 ID） |
| `summary` | 人读摘要 |
| `occurred_at` | 业务事件发生时间（非上链时间） |
| `sha256` | 规范化 JSON 的 SHA-256 |
| `payload` | 被存证内容（大文本，默认不返回） |
| `mode` | `local_hash` 仅本地哈希 / `mock` 本地模拟链 / `baas` 真实链 |
| `status` | `local_hash` / `pending` / `chained` / `failed` / `verified` / `mismatch` |
| `data_id` | BaaS 返回的 dataId（0x 前缀） |
| `chain_hash` | 链上 dataHash/hash |
| `block_number` / `chain_time` / `account` | 区块高度 / 上链时间 / 上链账户 |
| `attempts` / `last_error` / `batch_id` | 上链尝试次数 / 最近失败原因 / 批次号 |
| `verified_at` / `verify_result` | 最近一次链上校验时间 / 结论 |
| `chained_at` | 台账首次登记时间 |

### 类型字典（`kind`）

| value | label | 说明 |
|---|---|---|
| `trace` | 追溯链路 | 追溯结果，需显式 payload |
| `spc` | SPC 判异 | 判异记录快照 |
| `rca` | 根因分析 | 根因结论与证据链 |
| `rectify` | 整改工单 | 8D 工单快照 |
| `supplier` | 供应商风险 | 风险预警与评级快照 |
| `inspect` | 巡检结果 | 巡检批次命中情况 |
| `ts` | 时序异常 | 测点异常检测快照 |
| `report` | 质量报告 | 报告元信息与摘要 |

### 状态字典（`status`）

| value | 含义 |
|---|---|
| `local_hash` | 仅本地哈希，未上链 |
| `pending` | 待上链 |
| `chained` | 已上链 |
| `failed` | 上链失败 |
| `verified` | 链上校验通过 |
| `mismatch` | 链上校验不一致 |

### 口径铁律

1. **时间默认按 `chained_at`（台账登记时间）**；需要业务事件时间用
   `--time-by occurred_at`，需要上链时间用 `--time-by chain_time`。
   报数时必须写明用了哪个时间字段。
2. **成功率口径与看板一致**：分子 = `chained + verified`，
   分母 = `total - local_hash - pending`；分母为 0 时成功率返回 0 且标注口径。
3. **`hashConsistent` 只是本地 payload 重算哈希与 `sha256` 是否一致**，
   **不是**链上校验结论，不能宣称“已通过链上校验”。
4. **`keyword` 模糊匹配** `ref_id / summary / data_id / sha256` 四列；
   精确查单个对象用 `--ref-id` / `--data-id` / `--sha256` 或 `detail`。
5. **列表与摘要绝不返回 `payload` 全文**；`detail --with-payload` 才返回，
   且按字符数截断并标记 `truncated`。
6. 空结果返回 `ok:true` 与 0 值计数，不报错、不臆造数据。

## 二、子命令

| 子命令 | 作用 |
|---|---|
| `summary` | 过滤范围内总量 / 状态分布 / 类型分布 / 模式分布 / 成功率（**默认入口**） |
| `list` | 台账分页列表（不含 payload） |
| `detail` | 单条详情：`--kind + --ref-id`、`--id`、`--data-id` 定位；含本地哈希复算 |
| `trend` | 按日统计存证数量与状态分布，默认最近 14 天、上限 90 天 |
| `types` | 类型 / 状态 / 模式 / 时间字段字典 |
| `check` | 只读自检归档库可用性、表可查询性、枚举异常值与口径说明 |

通用过滤参数（各查询子命令共享）：
`--kind`、`--status`、`--keyword`、`--ref-id`、`--summary`、`--data-id`、
`--sha256`、`--mode`、`--batch-id`、`--start`、`--end`、`--days`、`--time-by`。
`kind`/`status`/`mode` 支持逗号分隔多值。通用参数 `--json`、`--limit` 同样可用。

```bash
cd skills/jac-blockchain-query/scripts
P=/root/anaconda3/bin/python

$P main.py summary --json
$P main.py summary --kind rectify,supplier --status chained,failed --json
$P main.py list --status failed --start 2026-12-01 --end 2026-12-16 --json
$P main.py list --keyword LOT-MQ-2610-B --json
$P main.py detail --kind rectify --ref-id RW001 --json
$P main.py detail --data-id 0x... --with-payload --json
$P main.py trend --days 14 --json
$P main.py types --json
$P main.py check --json
```

## 三、典型问法

| 问法 | 子命令 |
|---|---|
| 区块链存证一共有多少条、各状态多少 | `summary` |
| 哪些类型存证最多 / 整改和供应商各多少 | `summary --kind ...` / `types` |
| 12 月 1 日到 16 日有多少块存证、失败几条 | `summary --start ... --end ... --status failed` |
| 按摘要/摘要关键字/ID 搜存证 | `list --keyword ...` / `list --ref-id ...` |
| 某条存证的明细和哈希能不能复算 | `detail` |
| 近 14 天每天存证量 | `trend --days 14` |
| 存证类型和状态有哪些取值 | `types` |

## 四、禁止事项

- **不许**执行或声称执行了提交、回链校验、补链、删除（本技能没有这些接口）。
- **不许**把 `hashConsistent=true` 说成链上校验通过；链上校验结论看 `verifyResult`。
- **不许**输出 `payload` 全文、链凭证或配置口令。
- **不许**把 `occurred_at` 与 `chained_at` 混用后不注明时间口径。
- **不许**在数据为空时编造数量或类型分布。
