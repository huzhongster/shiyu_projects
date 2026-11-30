# 技能 / 子代理 全量扫描回归测试报告

> **2026-11-29 更新**：当前技能 **32 个（30 可执行 + 2 纯指引）**、子代理 **38 个**、
> 工具 **73 个**、数据字典 **153 表 / 2862 列**。新增 `fmg-mes-quality-ops` 与
> 质量运营/OEE/数据就绪/设备点位/追溯结构化工具。本报告正文是历史快照（26 技能 /
> 36 子代理 / 92 表），保留用于对照，不要再用正文数字做当前基线。

- 项目：峰梅 MES 数据智能体（`huaxiang_project`）
- 环境：`/root/anaconda3/envs/shiyu/bin/python` 3.12.13 ｜ deepagents 0.6.7 ｜ langgraph 1.2.2 ｜ DeepSeek `deepseek-v4-flash`
- 数据库：容器 `mssql-linux` / `HSMES_FengMei_SH_MP`（92 表 1917 列，只读账号）
- 审计产物：`log/reports/skills_subagents_audit.json`（可重复生成）
- 结论：**技能 26/26 通过、子代理 36/36 通过、协作链路可用**；本轮同时修复了 5 个真实缺陷（其中 2 个属功能性缺陷，非样式问题）。

---

## 1. 范围与方法

| 层 | 检查手段 | 覆盖 |
|---|---|---|
| 技能（`skills/`，26 个） | `tools/audit_skills_subagents.py` + `skills/_shared/check_skills.py --strict` + `tests/test_skill_execution.py` | frontmatter 契约、description 长度、正文规模、`##` 小节数、入口脚本存在性与同目录约束、`assets/*.sha256` 校验、表名引用有效性、**真实执行样本** |
| 技能工具桥（`core/skill_bridge.py`） | `tests/test_skill_execution.py`（13 项） | 成功 / 未知技能 / 纯 SOP / 超时 / 参数错误 / 信封字段 / 不留垃圾文件 |
| 子代理（`subagents/`，36 个） | 审计器调用 `registry.validate_registry()` + 逐代理静态检查 | 名字==目录、描述长度、prompt 体积、工具是否已注册、是否越权引用技能 |
| 协作 | 审计器 `coverage()` | 技能→子代理点名矩阵、工具使用率、孤儿工具、主代理持有的技能工具 |
| 端到端 | 真实 LLM + SSE（端口 8124）+ `subagents.selftest --skills --db` | 技能路由、子代理委派、事件流契约、答案质量 |

判定口径：`通过` = 无 error；`警告` = 不影响运行但违反建议项（如未点名技能）。

---

## 2. 技能清单（26 个）

`可执行` = 有入口脚本；`纯 SOP` = 只有 `SKILL.md`，由主代理按其正文作答。

| # | 技能 | 类型 | 入口 | 正文长度 | `##` 小节 | 表引用 | 结果 |
|---|---|---|---|---|---|---|---|
| 1 | `fmg-mes-barcode-rule` | 纯 SOP | — | 3994 | 8 | 8 | ✓ |
| 2 | `fmg-mes-dashboard` | 可执行 | `dashboard.py` | 3531 | 7 | 8 | ✓ |
| 3 | `fmg-mes-data-audit` | 纯 SOP | — | 6157 | 11 | 12 | ✓ |
| 4 | `fmg-mes-ddl-impact` | 纯 SOP | — | 4529 | 7 | 15 | ✓（警告¹） |
| 5 | `fmg-mes-dict` | 可执行 | `mes.py` | 2857 | 7 | 6 | ✓（警告¹） |
| 6 | `fmg-mes-equipment` | 纯 SOP | — | 3706 | 7 | 8 | ✓ |
| 7 | `fmg-mes-gluing` | 纯 SOP | — | 4055 | 8 | 4 | ✓ |
| 8 | `fmg-mes-integration` | 纯 SOP | — | 5350 | 9 | 10 | ✓ |
| 9 | `fmg-mes-lifecycle` | 纯 SOP | — | 4895 | 6 | 5 | ✓ |
| 10 | `fmg-mes-material-bind` | 纯 SOP | — | 4355 | 8 | 6 | ✓ |
| 11 | `fmg-mes-module-cell` | 纯 SOP | — | 4432 | 8 | 11 | ✓ |
| 12 | `fmg-mes-ng-rootcause` | 纯 SOP | — | 4648 | 10 | 5 | ✓ |
| 13 | `fmg-mes-ocv-recipe` | 纯 SOP | — | 5041 | 9 | 5 | ✓ |
| 14 | `fmg-mes-oee` | 纯 SOP | — | 3657 | 8 | 9 | ✓ |
| 15 | `fmg-mes-onboarding` | 纯 SOP | — | 4190 | 8 | 31 | ✓（警告¹） |
| 16 | `fmg-mes-permission` | 纯 SOP | — | 4745 | 9 | 12 | ✓ |
| 17 | `fmg-mes-print-label` | 纯 SOP | — | 5396 | 9 | 11 | ✓ |
| 18 | `fmg-mes-route-config` | 纯 SOP | — | 5377 | 9 | 23 | ✓（警告¹） |
| 19 | `fmg-mes-scaffold` | 可执行 | `scaffold.py` | 2694 | 9 | 3 | ✓ |
| 20 | `fmg-mes-spc-cpk` | 纯 SOP | — | 3681 | 8 | 10 | ✓ |
| 21 | `fmg-mes-sql-review` | 可执行 | `sql_review.py` | 3909 | 8 | 7 | ✓ |
| 22 | `fmg-mes-test-quality` | 纯 SOP | — | 5146 | 8 | 10 | ✓ |
| 23 | `fmg-mes-tightening` | 纯 SOP | — | 4205 | 9 | 4 | ✓ |
| 24 | `fmg-mes-trace` | 纯 SOP | — | 6273 | 7 | 16 | ✓ |
| 25 | `fmg-mes-welding` | 纯 SOP | — | 4176 | 8 | 6 | ✓ |
| 26 | `fmg-mes-workorder-bom` | 纯 SOP | — | 4806 | 8 | 9 | ✓ |

¹ 警告均为**示例表名/表名前缀**（`Pack_Test`、`Pack_Screw_Or_Test_Placeholder`、`SYS_SchemaMigration`），非真实数据表，与 `check_skills.py` 的豁免口径一致。

### 2.1 可执行技能的实测结果

| 技能 | 采样调用 | 耗时 | 输出 |
|---|---|---|---|
| `fmg-mes-dict` | `stats` | 22 ms | 92 表 / 1917 列的统计表 |
| `fmg-mes-scaffold` | `Pack_BatteryCodeRule` | 34 ms | 2490 字节实体类片段 |
| `fmg-mes-sql-review` | stdin 传 `SELECT * FROM …` | 30 ms | 规则命中表 |
| `fmg-mes-dashboard` | `--domain quality` | 31 ms | HTML 面板已生成 |

> 采样调用是必要的：早期审计用「无参调用」，argparse 以 exit 2 退出，被误判成技能失败；实际是「技能需要子命令」。审计器因此改为 `SKILL_SAMPLES` 逐技能给代表性参数。

---

## 3. 子代理清单（36 个）

| 子代理 | 工具数 | prompt_len | 描述长度 | 引用技能 | 结果 |
|---|---|---|---|---|---|
| `mes-aux-process-analyst` | 5 | 2025 | 55 | 0 | ✓ |
| `mes-barcode-rule-analyst` | 3 | 1809 | 53 | 0 | ✓ |
| `mes-cell-ingest-recon` | 4 | 1855 | 54 | 0 | ✓ |
| `mes-dashboard-designer` | 5 | 1978 | 59 | 0 | ✓ |
| `mes-data-quality-auditor` | 5 | 2047 | 48 | 0 | ✓ |
| `mes-data-steward` | 6 | 2264 | 58 | 0 | ✓ |
| `mes-ddl-impact` | 5 | 1919 | 47 | 0 | ✓ |
| `mes-equipment-analyst` | 4 | 1866 | 58 | 0 | ✓ |
| `mes-first-article-gate` | 3 | 1688 | 56 | 0 | ✓ |
| `mes-gluing-analyst` | 5 | 1894 | 46 | 0 | ✓ |
| `mes-integration-analyst` | 5 | 2045 | 47 | 0 | ✓ |
| `mes-intralogistics` | 4 | 1791 | 46 | 0 | ✓ |
| `mes-json-contract` | 4 | 1802 | 85 | 0 | ✓ |
| `mes-lifecycle-analyst` | 5 | 2138 | 48 | 0 | ✓ |
| `mes-masterdata-release` | 4 | 1949 | 63 | 0 | ✓ |
| `mes-material-bind` | 4 | 1884 | 54 | 0 | ✓ |
| `mes-module-cell-analyst` | 5 | 2108 | 48 | 0 | ✓ |
| `mes-ng-rootcause-analyst` | 7 | 2294 | 58 | 0 | ✓ |
| `mes-ocv-recipe-analyst` | 5 | 1978 | 59 | 0 | ✓ |
| `mes-oee-analyst` | 5 | 1916 | 52 | 0 | ✓ |
| `mes-onboarding-guide` | 5 | 2107 | 62 | 0 | ✓ |
| `mes-permission-analyst` | 3 | 1688 | 46 | 0 | ✓ |
| `mes-print-label` | 4 | 1954 | 56 | 0 | ✓ |
| `mes-retention-capacity` | 4 | 1867 | 47 | 0 | ✓ |
| `mes-route-config-auditor` | 4 | 1900 | 53 | 0 | ✓ |
| `mes-schema-scaffolder` | 4 | 1857 | 56 | 0 | ✓ |
| `mes-sequence-audit` | 3 | 1653 | 45 | 0 | ✓ |
| `mes-shift-handover` | 6 | 2247 | 50 | 0 | ✓ |
| `mes-spc-cpk-analyst` | 5 | 1888 | 55 | 0 | ✓ |
| `mes-sql-reviewer` | 4 | 2033 | 60 | 0 | ✓ |
| `mes-test-quality-analyst` | 6 | 2226 | 54 | 0 | ✓ |
| `mes-tightening-analyst` | 5 | 2011 | 52 | 0 | ✓ |
| `mes-traceability` | 6 | 2476 | 55 | 0 | ✓ |
| `mes-vision-appearance` | 5 | 1933 | 48 | 0 | ✓ |
| `mes-welding-analyst` | 5 | 2003 | 45 | 0 | ✓ |
| `mes-workorder-bom` | 4 | 1886 | 54 | 0 | ✓ |

- 全部工具名均已在工具注册表中存在（`missing_tools` 全空）。
- `prompt_len` 1653–2476，`description_len` 45–85，均在约定区间。
- 36 条警告全部是同一类建议项：**子代理未持有 `run_mes_skill`**。这是**设计如此**（技能只挂在主代理，避免同一份 SOP 在 36 个子代理里重复膨胀上下文）。

---

## 4. 协作矩阵结论

| 指标 | 结果 | 判读 |
|---|---|---|
| 技能被哪个子代理点名 | **0 / 26** | 技能 100% 由主代理持有并调用；子代理只拿事实，不拿 SOP |
| 工具使用率 | 48 / 50 | 两个孤儿工具即 `list_mes_skills`、`run_mes_skill`，由主代理独占 |
| 主代理技能工具 | `['run_mes_skill', 'list_mes_skills']` | 与 `SKILL_TOOLS` 定义一致，无第二通道 |
| 注册表全局问题 | 0 | 名字冲突、悬空工具、越权技能引用均为 0 |

链路示意：

```mermaid
flowchart LR
    U[用户问题] --> O[主代理 orchestrator]
    O -->|list/run_mes_skill| S[(skills/ 26 个)]
    S -->|dict/dashboard/scaffold/sql-review 执行| O
    S -->|SOP 正文 guidance| O
    O -->|task 委派 + 事实| A[36 个子代理]
    A -->|describe/search/query 只读工具| DB[(HSMES_FengMei_SH_MP)]
    A --> O
    O --> R[结论 + 证据 + SQL]
```

---

## 5. 本轮修复的缺陷

### 5.1 技能子进程继承终端 stdin → 审计挂起 90 s（严重）

`fmg-mes-sql-review` 从 stdin 读 SQL。审计调用时未传 `stdin_text`，`subprocess` 默认继承父进程的终端 stdin，脚本等输入等到超时。

```python
stdin=None if stdin_text is not None else subprocess.DEVNULL
```

修复后同一次调用 29–31 ms 返回。

### 5.2 纯 SOP 技能「返回了但什么也没返回」（功能性缺陷）

`guidance_only` 分支只返回一句「请按 SKILL.md 的 SOP 自行组织答案」，**SKILL.md 正文根本没下发**。主代理没有文件系统工具，等于 22 个技能对模型完全不可用；实测模型会连续调 20 次不同的技能试图找答案。

修复：`run_skill` 在 `guidance_only` / `no_script` 分支剥离 frontmatter 后把正文放进信封的 `guidance` 字段（上限 14 000 字符），`skill_tools.run_mes_skill` 命中该字段时把正文直接交给模型。

### 5.3 技能调用无预算 → 20 次连调、33 万输入 token（严重）

技能永不失败、内容又长，模型陷入「再查一个看看」的循环。修复：工具层硬上限 **6 次/轮**（`reset_skill_budget()` 由 `stream_answer` 每轮重置），超限直接回终止语。

### 5.4 调度旁白混进答案（体验缺陷）

模型在「带工具调用的回合」里写「我先查一下字典技能…」，这些文字被当作答案流给用户，最终 `message` 是十几段旁白拼贴。

修复：`stream_answer` 按**轮次**取文本——回合以 `tool_calls` 结束时该轮文字判为旁白丢弃，只有最后一轮（无工具调用）作为答案流出。`token` 事件因此只承载最终答案。

### 5.5 错误信息不可诊断

`skill_failed` 原本只报退出码。现在带最后一行 stderr，参数错误（exit 2）追加「缺少必需参数时先看 `--help`」。

---

## 6. 回归数据

| 检查项 | 命令 | 结果 |
|---|---|---|
| 单元/集成测试 | `pytest` | **146 passed, 1 skipped, 3 deselected**（8.9 s） |
| 数据库相关 | `pytest -m db` | 4 passed |
| 真实 LLM | `pytest -m llm` | 3 passed |
| 技能契约 | `python skills/_shared/check_skills.py --strict` | ✓ 通过 |
| 全量审计 | `python tools/audit_skills_subagents.py` | 技能 26/26、子代理 36/36、全局问题 0 |
| 自检 | `python -m subagents.selftest --skills --db` | ✓ 6 项（4 技能跑通、DB 只读 92 表 1917 列、图 7 节点） |

### 6.1 端到端（真实 LLM + SSE，端口 8124）

| 问题 | 技能调用 | 工具总数 | 输入 token | 耗时 | 答案首句 |
|---|---|---|---|---|---|
| Pack 全链路追溯方案 | 7（上限截断） | 8 | 98 462 | 19.5 s | `# Pack 电池包全链路追溯方案 ## 结论` |
| 上月不良 Top 5 定位 | 7（上限截断） | 8 | 95 700 | 15.7 s | `## 结论 “上月 Pack 线不良 Top 5”不能只查一张表…` |
| 能力介绍（无工具） | 0 | 0 | 14 191 | 3.0 s | `我是峰梅集团 MES 数据协调代理…` |

对照修复前同一问题：**20 次技能调用 / 331 227 输入 token / 33 s / 答案以「我先获取字典技能给出的权威表清单」开头**。

委派链路抽样（需多子代理的问题）：`task` 2 次 + 19 次 `describe_mes_table` + `write_todos`，子代理事件成对出现，无悬挂 step。

---

## 7. 遗留问题与建议

1. **技能与子代理的职责仍需显式化。** 目前 0/26 技能被任何子代理点名，全部靠主代理「记得先调技能」。若主代理跳过技能直接派单，答案口径就退化为模型知识。建议在 prompt 里维持现有路由表，并把 `fmg-mes-trace` / `fmg-mes-test-quality` 这类高价值 SOP 的关键表清单**固化进对应子代理 prompt**（只固化表名与关键列，不搬整份 SOP）。
2. **`prompt` 拼接答案的观感。** 现方案丢弃旁白后，`token` 事件只在最后一轮一次性到达（`token_events = 1`）。若前端需要打字机效果，应由前端按字数做动画，而不是让后端把旁白也当答案。
3. **审计器可继续增强。** 建议补：技能输出 schema 校验（`--json` 模式的字段）、子代理 prompt 与技能正文的**重复度**检测（避免同一口径两处维护）。
4. **`log/reports/skills_subagents_audit.json` 建议纳入 CI 工件**，对比历史基线，一旦技能正文或工具清单突变就报警。
