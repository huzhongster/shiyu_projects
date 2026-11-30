# 技术规划：附件优先问答（`cc-attachment-analysis`）+ 全表读取

## 一、背景与目标

用户上传附件后，系统已经把解析内容注入到消息最前面，但主提示词仍按“匹配 14 个技能 → 跑技能/子 Agent”的路由走。结果：
- “根据附件算 Cpk / 分析这个表格 / 这份工艺文件里公差多少”可能先被路由到 `capability-analysis`、`process-spec-analysis` 等子 Agent；
- 这些子 Agent 默认看不到父会话的附件内容，容易忽略附件或答错来源；
- 等它们跑完、结论无效，才回到模型自身知识，延迟很长。

目标：新增一个**轻量附件优先 skill**，并注入**确定性附件优先指令**，让模型在附件能回答时直接回答；附件不足时立即用模型内部知识补充并标注来源，而不是先跑一串技能/子 Agent。

**不新增 subagent**：subagent 每次 `task` 至少多一轮 LLM 调用，且不继承父会话附件上下文；它会更慢，与目标相反。skill 只增加一次 `read_file`，是最快路径。

同时修复 `attachment_read` 的读取上限：当前 Excel 只解析前 3 个 sheet、每 sheet 前 20 行，导致“附件数据分析”在真实大表上不可用。

---

## 二、现状结论（已核实）

- 14 个 `cc-*` 技能中**没有任何附件专用技能**；`cc-process-spec` 只读自己 `references/sources/` 下的 39 份 Markdown，不能处理用户上传文件。
- 附件解析链路完整：`core/doc_parse.py` → `core/attachment_parse.py` → `attachment_read`；支持 CSV/XLSX/DOCX/PDF/HTML/TXT/MD/JSON/图片。
- 附件内容通过 `core/attachment_parse.build_context()` 注入为**第一条 HumanMessage**（`routes/chat_routes.py:279-283`），附件路径指令紧随其后（`core/artifacts.py:370-390`）。
- 主提示词 `prompts/system_main.py:94-136` 的步骤 2 明确要求“按 14 个技能描述匹配”，没有“附件优先”分支；只在 `:201-215` 说“以附件内容为准”，但没有禁止先跑技能/子 Agent。
- `attachment_read` 的 `_full_text()` 复用内联解析的 `limits`（`core/attachment_parse.py:651`），因此 Excel 超过 20 行/3 个 sheet、DOCX 表格超过 20 行时**读不到**；提示词却说可以读，存在误导。
- `tests/test_attachment_parse.py` 只测了 CSV 的 `read_slice`，没有测 XLSX/DOCX 全表读取；`tests/test_artifacts.py:413-418` 只测 workspace 指令，没有测附件指令。

---

## 三、目标行为（模型决策表）

| 情况 | 模型动作 |
|---|---|
| 附件能直接回答（摘录/总结/解释/对比/简单计算） | 直接用附件内容回答；**不调用** `ts_query`/`ts_aggregate`/`ts_stats`/`capability_*`/`spc_*`/`rca`，也不调用 `task` 子 Agent |
| 附件只覆盖一部分 | 先答附件部分；用 `attachment_read` 补读；仍不足则说明缺什么，再用模型内部知识补充 |
| 附件完全不能回答 | 直接说“附件未提供 X”；立即按第六章用模型内部知识补充并标注 `[模型内部知识]`，不要为了补结论去跑无关技能 |
| 问题明确需要时序库/质量分析，附件只是对照 | 先给附件结论，再走原技能/子 Agent；两部分分开写 |
| 纯概念问题（附件只是背景） | 可直接用模型知识回答，但必须标注“模型内部知识”，不得伪装成附件/系统数据结论 |
| 附件解析失败/图片无描述 | 如实说明原因；不猜、不编造 |

输出必须区分三种来源：
1. 附件内容 → 引用「附件 N（文件名）第 X 张表 / 第 Y 行」；
2. 系统时序/质量数据 → 引用工具或技能口径；
3. 模型内部知识 → 按第六章固定标记块，`source_label=模型内部知识`，每条 `[模型内部知识]`。

---

## 四、改动清单

### 4.1 新增 `skills/cc-attachment-analysis/SKILL.md`

新建目录 `skills/cc-attachment-analysis/`，只放 `SKILL.md`，不需要 `scripts/`、不需要 `references/sources/`，因此：
- `SkillsMiddleware` 自动发现，无需改 `server.py`；
- `cc_docsync.py` 忽略（未加入 `conf/cc_doc_distribution.json`）；
- `check_skills.py` 只做 frontmatter/正文检查。

Frontmatter（严格按 `check_skills.py:59-73` 的 6 键契约）：
```yaml
---
name: cc-attachment-analysis
description: 用户上传附件（Excel/CSV/Word/PDF/图片）后的「附件优先」问答与分析。当用户说「根据附件」「这个表格/文件/截图」「帮我看看上传的资料」「总结附件」「用附件里的数据算…」「这份文档里写了什么」「附件里的第 N 行/第 N 列是多少」时使用。先直接基于后台解析出的附件内容回答；附件足够时不要先调用时序库/质量/根因技能或子 Agent。附件未覆盖的部分，立即按第六章用模型内部知识补充并标注来源。不适用：用户明确要求查时序库/做 SPC/根因/OEE 且附件只是对照材料。
license: MIT
allowed-tools: Read, attachment_read
metadata:
  domain: changcheng-diecast
  language: zh-CN
---
```

正文必须包含：
1. **先定位证据**：附件 N、文件名、`attachment_id`、表名/sheet、文档章节、图片描述。
2. **决策表**（即上面第三节），明确“附件足够时不要先跑技能/子 Agent”。
3. **附件补读**：
   - `attachment_read(attachment_id="...", selector="<sheet/表名>", offset=0, limit=80)`；
   - `selector` 用于 Excel sheet / Word 表格名；CSV 可省略；
   - `offset` 是**文本行号，不是数据行号**；按返回的 `to_line` 续读；
   - Excel 多 sheet 要逐个读，不能把第一个 sheet 当全部；
   - 图片只有视觉描述，不能推断像素。
4. **附件不足时**：先写“附件未提供 X”；再按第六章输出内部知识补充块；给出“要补哪些字段/行/数据才能回答”。
5. **计算规则**：只对附件里明确出现的数字做加减乘除/简单统计，写明样本数、单位、口径；附件没有的行/列不许补；Cpk/SPC/趋势等复杂统计需要足够样本，不足时走第 4 步。
6. **红线**：
   - 不许先跑 TSDB/质量/根因技能再回答附件问题；
   - 不许把附件内容说成“系统数据分析结果”；
   - 不许编造附件没有的行/列/数字；
   - 不许把模型内部知识写成附件结论；
   - 附件解析失败时如实说明，不猜。
7. **输出模板**：结论 → 附件依据（附件 N/表/行）→ 附件未覆盖 → 内部知识块（仅需要时）。

### 4.2 附件优先确定性指令：`core/artifacts.py:370-390`

在 `build_attachments_directive()` 中、现有路径说明之外，增加以下块（该函数只在有附件时调用，`_build_input_messages` 已把它插在附件解析内容之后、workspace/language/history 之前）：

```
[SYSTEM ATTACHMENT-FIRST DIRECTIVE]
本轮有附件，附件解析内容已置于最前。
0. 先判断问题能否由附件回答；能则由你直接回答。不要先调用 ts_query / ts_aggregate /
   ts_stats / capability_* / spc_* / rca 或 task 子 Agent。
1. 需要更多行/表：attachment_read(attachment_id=..., selector="<sheet/表名>",
   offset=0, limit=...)。offset 是文本行号，不是数据行号；按返回的 to_line 续读。
2. 附件不足以回答时：明确说附件缺什么，然后按第六章用模型内部知识补充，
   标注 [模型内部知识]；不要为了补结论去跑无关技能。
3. 只有用户明确要求查时序库/质量分析，或附件只是对照材料时，才走原技能/子 Agent；
   先写附件结论，再写系统数据结论，两者分开。
4. 引用附件写成「附件 N（文件名）第 X 张表 / 第 Y 行」；图片写「附件 N 的图片描述」。
```

这一块是本次“延迟”问题的核心：它和附件解析内容一起出现在模型第一次决策之前，不依赖模型先匹配 skill。

### 4.3 主提示词路由与附件规则：`prompts/system_main.py`

1. **模块 docstring `:6`**：`14 个 cc-* 技能` → `15 个`。
2. **第三节路由原则 `:94-136`**：
   - 在步骤 1 前增加步骤 0：
     ```
     0. **先看附件**：如果本轮消息带有「## 用户本轮上传的附件」，先按附件优先规则判断：
        能由附件回答的，直接回答，不要先跑时序/质量/根因技能或子 Agent；
        附件未覆盖的部分，按第六章用模型内部知识补充并标注来源。
        只有用户明确要求查时序库/质量分析，或附件只是对照材料时，才走下面的技能链。
     ```
   - `:102` 的 `14 个技能` → `15 个`。
   - `:107` 的 `### 14 个技能速查` → `### 15 个技能速查`。
   - 表格新增一行：
     `| cc-attachment-analysis | 用户上传附件后的「附件优先」问答：总结/解释/对比/用附件数据做简单分析；附件足够时不先跑时序技能 | 附件只是对照、问题明确要求查时序库/质量分析时走原技能；附件数据不是 TSDB |`
   - 默认链路前加一句：`**有附件时先走附件优先，不要直接进入下面的分析链。**`
3. **`用户上传的附件` 小节 `:201-215`** 增加：
   - “附件优先：能由附件回答的，不要先调用 TSDB/质量/根因技能或子 Agent。”
   - “附件不足时，先用 `attachment_read` 补读；仍不足，直接说附件缺什么，再按第六章用模型内部知识补充并标注。”
   - “附件结论与系统数据结论分开写；附件数据不是 TSDB 数据。”

### 4.4 全表/多 sheet 读取：`core/doc_parse.py` + `core/attachment_parse.py`

**`core/doc_parse.py`**
- 新增常量：`FULL_READ_MAX_ROWS = 5000`、`FULL_READ_MAX_SHEETS = 999`。
- `parse_file(path, ext, limits=None, *, include_images=False, full=False)`：
  - `full=True` 时传给 `_parse_docx` / `_parse_xlsx`；
  - 默认 `False`，保持 `parse_row` 的内联摘要行为不变。
- `_parse_xlsx(path, limits, *, full=False)`：
  - `max_sheets = 999 if full else inline_sheets`；
  - `max_rows = 5000 if full else inline_table_rows`；
  - full 模式下仍用 `_table_to_text(t, limit=max_rows)` 生成完整文本，但**不把大 `tables` 放进结果**（避免缓存 5000 行预览）；
  - 仍受 `MAX_TEXT_CHARS=400_000` 截断，并写 warning。
- `_parse_docx(path, limits, *, include_images=False, full=False)`：
  - `max_rows = 5000 if full else inline_table_rows`；
  - full 模式下表格行直接写入 `lines`，不把大 `tables` 放进结果；
  - 仍受 400k 字符截断。
- CSV/HTML/PDF 本来就是全文文本，不需要改。

**`core/attachment_parse.py`**
- `_full_text(row)`：`doc_parse.parse_file(..., full=True)`，这样 `attachment_read` 能读 Excel 全部 sheet/更多行、DOCX 表格更多行，而摘要仍只展示 20 行。
- `_table_block()` 的提示改为：
  `attachment_read(attachment_id="...", selector="<表名>", offset=0, limit=100)`；
  明确 `offset` 是文本行号，不是数据行号；按 `to_line` 续读。
- 文本型附件的提示也改为 `offset=0` 起读，避免误导性的 `offset=40`。

### 4.5 `attachment_read` 安全上限：`tools/server_tools.py:752-805`

- 更新 docstring：说明 Excel/Word 会读取完整表格，`selector` 是 sheet/表名，`offset` 是文本行号，单次最多 400 行。
- 在 `core/attachment_parse.read_slice()` 中：
  - `selector` 命中后，截到下一个 `\n[` 标记之前，避免 `total_lines` 跨到下一张表；
  - 单次返回文本超过 40,000 字符时按换行截断，并返回 `truncated: true`、更新 `to_line`；
  - 这样 `_dumps()` 不会因为 60k 硬截断而破坏 JSON。
- 工具返回增加 `truncated` 字段和“按 to_line 续读”的 note。

### 4.6 文档与计数同步

- `readme.md:94`：`14 个 cc-* 技能` → `15 个`。
- `readme.md:257`：`技能 14 个` → `技能 15 个`。
- `api_docs/chat_portal_api.md:25`：`"skills_count":14` → `15`。
- `prompts/system_main.py:6,102,107`：14 → 15。
- `docs/长城汽车压铸时序分析技能层_技术方案_v1.md` 中 14 个技能/14 个技能计数的描述同步为 15（若该文档仍在维护）。
- `conf/cc_doc_distribution.json` **不改**：新 skill 没有 `references/sources/`，`cc_docsync` 自动忽略。
- `tests/test_docs_sync.py` 的 13 个分发目标、89 份副本**不变**。

### 4.7 测试

- `tests/test_attachment_parse.py`
  - `test_xlsx` 增加：`full=True` 后正文包含第 25 行（如 `班1 | 1024 | 3`）和第二个 sheet；`full` 结果 `tables` 为空；内联结果仍只显示 20 行。
  - `test_docx` 增加：`full=True` 后表格第 25 行可见。
  - 更新原来的 `"完整数据可用 attachment_read 读取"` 断言为检查 `"attachment_read"` 和 `"offset=0"`。
- `tests/test_artifacts.py:413-418`
  - 引入 `build_attachments_directive`，断言输出包含：
    `ATTACHMENT-FIRST`、`attachment_read`、`模型内部知识`、`不要先调用`、`附件 N`。
- `tests/test_prompt_assembly.py`
  - 主提示词包含 `cc-attachment-analysis` 和 `15 个技能速查`；
  - 读取 `skills/cc-attachment-analysis/SKILL.md`，断言 frontmatter `name`、正文含 `attachment_read` / `模型内部知识` / `不要先调用`；
  - 断言 `build_attachments_directive` 的附件优先短语。
- `tests/test_api_smoke.py:60-66`
  - 把 `attachment_parse` 加入 `SSE_EVENT_TYPES`（目前缺失，带附件流式请求会被误判为未知事件）。
  - `SKILL_COUNT` 是动态统计，新 skill 有 `SKILL.md`，`/api/portal/status` 与测试会自然变成 15，无需硬编码。
- 可选（`--with-chat`）：新增附件对话用例：上传 25 行 CSV → 问“第 25 行的值”，断言回答引用附件、`tool_calls` 不含 `ts_query`/`capability_*`/`spc_*`/`rca`；再问附件未覆盖的问题，断言 `knowledge_supplement.source_label=模型内部知识`。

---

## 五、实施顺序

1. **P0**：新增 `skills/cc-attachment-analysis/SKILL.md`，跑 `check_skills.py`。
2. **P1**：`core/artifacts.py` 附件优先指令 + `tests/test_artifacts.py`。
3. **P2**：`prompts/system_main.py` 路由/附件规则 + 15 个技能表。
4. **P3**：`doc_parse.py` / `attachment_parse.py` 全表读取 + `attachment_read` 安全上限 + 测试。
5. **P4**：文档计数、`tests/test_prompt_assembly.py`、`tests/test_api_smoke.py`。
6. **P5**：重启服务，跑全量离线测试 + 手工附件用例。

---

## 六、验收

离线：
```bash
python3 skills/_shared/check_skills.py --check-references
# 期望：技能 15 个 | ERROR 0 | WARN 0，13 个技能 / 89 份副本（新 skill 无副本）

python3 skills/_shared/cc_docsync.py --check --all
# 期望：OK（新 skill 不在分发目标中）

python3 tests/test_attachment_parse.py
python3 tests/test_artifacts.py
python3 tests/test_prompt_assembly.py
python3 tests/test_answer_policy.py
python3 tests/test_conclusion_guard.py
python3 tests/test_knowledge_runtime.py

CC_TEST_BASE=http://127.0.0.1:8221 /root/anaconda3/envs/shiyu/bin/python tests/test_api_smoke.py
```

手工在线：
1. 上传一个 25 行 CSV，问“根据附件，第 25 行的值是多少？”→ 回答引用附件，`tool_calls` 不含 `ts_query`/`capability_*`/`spc_*`/`rca`。
2. 上传一个 2 sheet、每 sheet 25 行的 XLSX，问“第二个 sheet 第 25 行？”→ `attachment_read(selector="第二个 sheet 名", offset=0)` 能读到；不再被 20 行上限卡住。
3. 问一个附件里没有答案的问题 → 回答明确“附件未提供 X”，并返回 `knowledge_supplement`：
   `source=model_general_knowledge`、`source_label=模型内部知识`、`is_data_analysis=false`。
4. 问一个“附件 + 时序库”联合问题 → 先附件结论，再时序结论；工具调用只在与时序部分相关时出现。
5. 检查流式 `attachment_parse` 事件不再被 smoke 测试判为未知类型。

---

## 七、风险与回滚

- **模型仍可能先跑技能**：附件优先是“提示词 + 确定性指令”，不是代码级硬门禁。若实测仍不生效，再加 middleware 或专用附件 agent；当前方案改动小、可回滚。
- **大 Excel 全表读取**：5000 行/sheet、999 sheets、400k 字符上限；`_full_text` 缓存 32 份。若现场 Excel 更大，可调低 `FULL_READ_MAX_ROWS` 或在 `attachment_read` 中按 sheet 分段读。
- **单次读取过大**：`read_slice` 40k 字符上限 + `to_line` 续读，避免 `_dumps` 60k 硬截断破坏 JSON。
- **技能计数变化**：所有写死 14 的地方必须同步为 15；`cc_docsync` 的 13/89 不变。
- **回滚**：删除新 skill 目录 + 移除 `build_attachments_directive` 新增块 + 恢复 `parse_file(full=False)` 调用即可；已有 `conclusion_status`/`knowledge_supplement` 机制不受影响。