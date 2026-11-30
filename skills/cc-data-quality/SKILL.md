---
name: cc-data-quality
description: >
  长城压铸时序库的数据质量闸门（连 InfluxDB 实测，只读不写）。
  13 项检查覆盖连通性、存储模型（tag/field 集合）、预留表、行数对账、
  series 覆盖、时间范围、逐小时覆盖、逐 series 行数对账、采集延迟、
  拒收率、1 分钟降采样、口径缺口与冻结前缀；另有拒收专项分析、采样覆盖诊断，
  以及给其它技能当前的「存储不变量」机检闸门。任何分析结论在给出之前
  都应先过本技能——判定 FAIL 时下游必须拒绝出结论。
license: MIT
compatibility: 需要能连上 InfluxDB 2.x（token 走 CC_INFLUXDB_TOKEN 环境变量）；依赖 influxdb-client 与项目 dict/、conf/。
allowed-tools: Read Bash
metadata:
  domain: changcheng-diecast
  scripts: dq_report, reject_breakdown, coverage_check, invariant_check
---

# 数据质量闸门（cc-data-quality）

## 这个技能解决什么问题

时序分析最常见的翻车方式不是算错公式，而是**拿一份本身就残缺的数据一本正经地
出结论**：导入中断少了三千行、某个点位全是 `-1e7` 哨兵、换了时间窗但没数据、
降采样表里混进了旧白名单的残留 series……这些都不报错，只会让结论变成幻觉。

本技能是**唯一**有权回答「这份数据能不能用来出结论」的地方：

| 问题 | 用什么 |
|---|---|
| 这批数据到底能不能分析？ | `dq_report.py` |
| 拒收的 4,320 行是什么？会不会影响结论？ | `reject_breakdown.py` |
| 这个点位是不是有断档？采样密度够吗？ | `coverage_check.py` |
| 库结构有没有被改坏（给别的脚本当前置守卫）？ | `invariant_check.py` |

## 目录结构

```
cc-data-quality/
├── SKILL.md
├── references/
│   ├── checks_catalog.md               # C01–C13 判据与阈值出处
│   └── postmortem_percentile_bug.md    # 间隔分位数 bug 复盘（为什么白名单会变）
└── scripts/
    ├── _dq_checks.py                   # 13 项检查的共享实现（不是 CLI）
    ├── dq_report.py                    # 总检报告（闸门主入口）
    ├── reject_breakdown.py             # 拒收专项
    ├── coverage_check.py               # 采样覆盖诊断（描述性，不是闸门）
    └── invariant_check.py              # 存储不变量机检（前置守卫）
```

## 参考文档（证据层）

`references/_index.md` 列出属于本技能的 4 份文档；`references/checks_catalog.md` 是原有的
C01–C13 判据文档。

**注意：这四份文档的用途与 C01–C13 完全不同。** C01–C13 检查的是**时序库不变量**
（存储层事实），而文档检的是**源文档自身的缺陷**（工艺文件层事实）。两者不得混编：

| 层 | 检查对象 | 命中后怎么办 |
| --- | --- | --- |
| C01–C13 | TSDB 行、字段、时间戳、重复上报 | 阻塞分析并报告 |
| D01–D13 | `md_docs/md` 原文的表格矛盾、空行、模板污染 | **不得自动修**，只登记并提醒人工变更 |

D01–D13 的实现与规则表在 `../cc-process-spec/scripts/doc_lint.py`
（`python3 skills/cc-process-spec/scripts/doc_lint.py --list-rules` 可查当前口径），
本技能只负责「文档层事实不进 C 系列」这条边界，不重复实现规则。

已经确认的文档缺陷（当前基线 42 条，完整清单以
`python3 skills/cc-process-spec/scripts/doc_lint.py` 输出为准）：

| 文档 | 缺陷 | 编号 |
| --- | --- | --- |
| `10-品质检查标准` | 模板污染：正文残留 `CM61A` / `CM52B` / `ADC12` 等非本产品文字 | D10 |
| `08-3-包装规范` | 正文写 27 kg / 90 kg / 3 层，表内写 36 kg / 112 kg / 2 层（**自相矛盾**） | D08 |
| `04-4-冷却水-左2至4号模` | 抬头左右件写错（文件名为左件，表内产品名写「右前减震塔」） | D09 |
| `04-7-喷涂参数` | 以模具图标注喷涂位置，正文没有参数数值表（无可解析规范值） | D04 |
| `04-5-模具温度场` | 参数表列结构特殊，现有解析器识别不到参数行 | D04 |
| `06-原辅材料清单` | 第 14/15 项单只用量为空 | D13 |
| `供应商质检报告/*` | 「抽样数量/实测值/判定结果」三栏空白（**正文已显式声明**，不是表格缺陷） | — |
| `控制计划-宝马` / `04-1` | 同一参数多处取值不一致（如「密度当量」≤1.4% vs ≤2%；「V>P转换条件」三行三个值） | D12 |

四条硬约束：

1. **`sources/` 不许改**（手改会被 `--check` 判 `LOCAL_EDIT`）。
2. **文档缺陷不进 C 系列**：C 编号是 TSDB 不变量契约，混入文档规则会让闸门语义失效。
3. **不许拿文档"纠正"数据库**：发现文档与数据不一致时，只能报告双方口径，
   不得修改任一方。
4. **图片即空白**：`assets/` 未镜像，正文无文字则视为不可得，不许根据图片文件名推测内容。

## 工作流

### 步骤 1 · 先跑闸门，别看数据

```bash
python3 scripts/dq_report.py --fmt table
```

判定级别与后续动作是**硬绑定**的：

| 总判定 | 退出码 | 下游允许做什么 |
|---|---|---|
| `PASS` | 0 | 可以正常出结论 |
| `WARN` | 0（`--strict` 时 1） | 可以出结论，但**每条结论必须带上对应告警说明** |
| `FAIL` | 2 | **禁止出结论**，只能回报「数据链路有问题 + 具体哪项」 |

不许自作主张把 FAIL 降级成「注意一下」。判定为 FAIL 时唯一正确的回答是说明
哪一项不达标、影响哪些分析、需要谁去修。

### 步骤 2 · 逐项读，别只看总判定

13 项检查的身份：

| 编号 | 检查项 | 判据 | FAIL 意味着 |
|---|---|---|---|
| C01 | 连通性与数据可读 | 能查到主表 | 库/凭证/网络问题 |
| C02 | 存储模型（tag/field 集合） | tags=`dataType,deviceId,paramCode`；fields=`arriveLagMs,batchId,paramValue,shift` | 序列基数变了，所有分组查询语义失效 |
| C03 | 预留 measurement 为空 | `equipment_status`、`equipment_alarm` 均 0 行 | 状态机/报警 schema 未同步，可用率会算错 |
| C04 | 行数对账 | 主表 + 拒收表 == CSV 行数（212,847） | 导入中断，有数据没进来 |
| C05 | series 覆盖 | 字典 78 点 − 3 个全无效 == 实有 | 该有的 series 没落库，或全无效点位漏拒收 |
| C06 | 时间范围与跨度 | 落在 2026-08-01 且跨度 ≈ 24h | 时间口径错（时区/精度） |
| C07 | 逐小时覆盖 | 24 个非空小时桶 | 某几个小时整段缺失 |
| C08 | 逐 series 行数对账 | 每条 series 行数 == 字典 `count − invalidRows` | **数据丢失**（最硬的一项） |
| C09 | 采集延迟 `arriveLagMs` | p95 ≤ 5000ms、max ≤ 60000ms | 链路延迟，实时性结论不可信 |
| C10 | 拒收率（扣除已知点位） | 净拒收率 < 2% | 上游格式/取值异常 |
| C11 | 1 分钟降采样 | 表内 series 集合 == `tmp/downsample_plan.json` 白名单 | 旧白名单残留污染高频分析 |
| C12 | 口径缺口（单位/规范限/含义） | 信息项，不影响判定 | —— |
| C13 | 冻结前缀（寄存器不刷新） | 开头连续恒定段 ≥1800 s 且解冻后确有变化 → WARN（设定值序列不算） | 统计量被重复常量污染，相关方向会错 |

只跑其中几项：`--only C02,C04`。存成文件：`--save`（落到 `tmp/skills_report/`）。

### 步骤 3 · 拒收率永远看「净」值

```bash
python3 scripts/reject_breakdown.py --by point
python3 scripts/reject_breakdown.py --by hour --samples 5
python3 scripts/reject_breakdown.py --from-csv      # 离线复核，不连库
```

当前 4,320 行拒收**全部**来自 3 个上游未接信号的点位
（`VACU2_V_VAC_I` / `VI2_P_VAC_MIN` / `VI_V_EVAC`，全天 `-1.0E7` 哨兵）：

* **总拒收率 2.03%** —— 看着已经踩线；
* **净拒收率 0.00%** —— 扣除这 3 个点位后，其余 75 个点位一条都没被拒。

所以结论里必须写「净拒收率」，并且明确这是**上游未接信号**，不是数据质量问题。
把总拒收率当质量问题报出去，会让现场去查一个根本不存在的解析 bug。

### 步骤 4 · 覆盖问题用对工具

`coverage_check.py` 是**诊断**工具，不是闸门：

```bash
python3 scripts/coverage_check.py                    # 全部点位采样画像
python3 scripts/coverage_check.py --max-gap-min 3 --only-problems
python3 scripts/coverage_check.py --device SP-YZ-JQ0648
```

它给出 `OK / GAP / HOURS / FLAT` 四种标签与最大断档。注意：**行数够不够**要看
C08（逐 series 精确对账），不能拿「采样间隔理论值」去算——

> 实测反例：`RE_S_I_A` 的间隔 p50 是 3s，24h 只有 6,019 个样本（理论 28,800），
> 比值 20.9%；而同一批数据里 `B_AXIS_LOAD` 的比值是 99.8%。
> 现场点位本来就是**非均匀采样**（值变化才上报），跨 series 的比值能从 21%
> 跨到 100%，用 90% 当线会把 7 条完全正常的 series 全判成数据丢失
> （旧实现就是这么误报的）。C08 用「字典记录的实际行数」逐条对账，
> 75 条 series 合计 208,527 行分毫不差，才是真正能发现数据丢失的判据。
> 详见 `references/checks_catalog.md`。

### 步骤 5 · 别的技能怎么复用这道闸门

`invariant_check.py` 只查**结构性不变量**（8 项，输出一行一条 `OK/FAIL`），
适合被其它脚本当前置守卫：

```python
from invariant_check import ensure_invariants
ensure_invariants()          # FAIL 直接抛 RuntimeError，调用方无需自己判断
```

```bash
python3 scripts/invariant_check.py                # 人看的
python3 scripts/invariant_check.py --json         # 机读
python3 scripts/invariant_check.py --quiet        # 只输出非 OK
python3 scripts/invariant_check.py --only tags,series
```

退出码：`0` 全通过 / `2` 有 FAIL（**下游必须拒绝出结论**）/ `1` 仅 WARN 且
`--strict` / `3` 前置条件缺失（连不上库、字典读不到）。

## 脚本速查

```bash
# 闸门主入口
python3 scripts/dq_report.py
python3 scripts/dq_report.py --fmt table
python3 scripts/dq_report.py --only C01,C02,C04,C08
python3 scripts/dq_report.py --fmt json | jq '.verdict'
python3 scripts/dq_report.py --save --strict

# 拒收专项
python3 scripts/reject_breakdown.py --by point
python3 scripts/reject_breakdown.py --by hour
python3 scripts/reject_breakdown.py --from-csv --fmt table

# 采样覆盖诊断
python3 scripts/coverage_check.py --only-problems
python3 scripts/coverage_check.py --param PW_T_CYC --max-gap-min 5

# 存储不变量守卫
python3 scripts/invariant_check.py
python3 scripts/invariant_check.py --json --quiet
```

除 `invariant_check.py` 外都支持 `--fmt md|csv|json|table`、`--out <路径>`、
`--start/--stop`（默认 2026-08-01 全天）。

## 当前客观事实（2026-11-03 实测）

| 项 | 值 |
|---|---|
| 主表 / 拒收表 | 208,527 行 / 4,320 行（合计 = CSV 212,847） |
| series | 75 条（78 点位 − 3 个全无效） |
| 时间范围 | 2026-08-01 00:00:01 → 23:59:58（24.0h，24 个非空小时桶） |
| 采集延迟 | p95 = 6ms，max = 65ms |
| 拒收率 | 总 2.03% / **净 0.00%** |
| 1 分钟降采样 | 12,942 行 / 9 series / 23.98h（= 原始表的 6.2%） |
| 口径缺口 | 单位 0/78、规范限 0/78、含义 0/78 |
| 闸门总判定 | `PASS 11 / INFO 1`，退出码 0 |

C12（口径缺口）是**信息项**，永远不参与判定：它记录的是「现场还没给单位/规范限」，
属于业务侧缺口，不是数据链路问题。曾出现的 C11 WARN 在 2026-11-03 重建降采样
任务并清掉旧白名单残留后已转 PASS。

## 红线

* FAIL 时**不许**给出业务结论，只能给「数据链路问题 + 定位」；
* WARN 时结论**必须**带上对应告警原文，不许省略；
* 拒收率一律报**净**值，并说明 3 个已知未接信号点位；
* **不许**改 `conf/cc_thresholds.json` 里的判定线来把 FAIL 变 PASS
  （要调阈值，先在 `references/checks_catalog.md` 里写清依据）；
* `coverage_check.py` 的结论**不能**替代 C08 的行数对账；
* 本技能全程只读，任何 `delete`/`write` 都走 `cc-influxdb-skill` 的脚本。

## 与其他技能的关系

```
              cc-point-catalog（字典：应有行数 / 可用性）
                        │
                        ▼
                 cc-data-quality  ← 前置闸门（本技能）
                        │  PASS / WARN 才继续
      ┌─────────────────┼─────────────────┬──────────────────┐
      ▼                 ▼                 ▼                  ▼
cc-anomaly-detection  cc-rca      cc-cycle-time      cc-shift-analysis / cc-spc
```

下游技能可以直接 `from invariant_check import ensure_invariants` 把守卫内嵌，
失败时抛出「存储不变量被破坏」而不是硬算。
