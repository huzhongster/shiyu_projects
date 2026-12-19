---
name: root-cause-analysis
description: >
  设备智能失效根因分析技能。针对产线设备突发故障、隐性失效、产能下降、
  产品不良关联设备问题，实现从"故障现象"到"根本原因"的智能溯源，
  替代人工经验排查。包含7大分析维度：报警事件提取、故障现象识别、
  多维度根因分层溯源、故障关联分析、历史故障相似匹配、根因可信度量化、
  失效闭环复盘。
license: MIT
allowed_tools:
  - analyze_date
  - run_identify_fault_phenomena
  - run_trace_root_cause_layers
  - run_analyze_fault_correlation
  - run_match_historical_faults
  - run_quantify_root_cause_credibility
  - run_review_fault_closure
---

# 设备智能失效根因分析技能

## 技能概述

本技能针对产线设备突发故障、隐性失效、产能下降、产品不良关联设备问题，
实现从"故障现象"到"根本原因"的**全链路智能溯源**，替代人工经验排查。

基于 PLC 产线日志文件，提供 **7 大分析维度**，覆盖故障全生命周期：

1. **报警事件提取与时间线分析** — 基础维度：提取 ERROR/ALARM 事件、追踪传导链
2. **故障现象智能识别** — 自动识别7类失效现象（卡顿/启停异常/参数偏移/间歇性故障/隐性失效/节拍变慢/良率关联）
3. **多维度根因分层溯源** — 四层模型定位（硬件层/参数层/工况层/运维层）
4. **故障关联分析** — 单一/连锁/批量共性故障鉴别 + 假象区分
5. **历史故障相似匹配** — 基于语义+时序相似度复用历史案例
6. **根因可信度量化** — 五因子加权模型输出概率排序
7. **失效闭环复盘** — 故障后自动复盘准确率、更新案例库

## 适用场景

| 场景 | 推荐分析维度 |
|------|-------------|
| 突发停机排查 | 1（报警提取）→ 3（根因分层）→ 5（可信度量化） |
| 设备效率持续下降 | 2（现象识别）→ 3（根因分层）→ 4（关联分析） |
| 同类故障反复出现 | 2（现象识别）→ 6（历史匹配）→ 5（可信度量化） |
| 质量问题关联设备 | 1（报警提取）→ 4（关联分析）→ 3（根因分层） |
| 故障修复后复盘 | 7（闭环复盘） |
| 新故障无头绪排查 | 2（现象识别）→ 3（根因分层）→ 6（历史匹配）→ 5（可信度量化） |
| 月度/周度故障总结 | 1（报警提取）→ 4（关联分析） |

## 支持的时间表达方式

所有分析维度共用以下日期/时间范围表述：

- 单日：`2026-02-19`、`2月19日`、`昨天`
- 多日范围：`2026-02-19 到 2026-02-21`、`2月19日至2月21日`
- 整个月：`2026年2月`、`2月份`
- 多个具体天：`2月19日和2月21日`、`3月1日、3月3日`
- 星期范围：`本周`、`上周一到周五`、`星期一到星期三`
- 自定义区间：`最近三天`、`本月前一周`

## 输入参数

所有分析维度脚本共用以下标准参数：

| 参数 | 类型 | 必填 | 说明 | 示例 |
|------|------|------|------|------|
| date | string | 否 | 单个日期，优先级高于 `period` | `2026-02-19` |
| period | string | 否 | 时间表达式，支持日期区间、整月、最近N天、星期范围等 | `2026-02-19 到 2026-02-21` |
| start_date | string | 否 | 起始日期，与 `end_date` 配合指定闭区间 | `2026-02-19` |
| end_date | string | 否 | 结束日期，与 `start_date` 配合指定闭区间 | `2026-02-21` |
| dates | string | 否 | 多个逗号分隔的日期列表 | `2026-02-19,2026-02-21` |
| month | string | 否 | 月份范围 | `2026年2月` |
| weekday | string | 否 | 按星期过滤 | `周一到周五` |
| output | string | 否 | 输出报告文件名 | `report_20260219.md` |
| output_dir | string | 否 | 输出报告目录 | `/data/reports/` |

> 注：如果同时提供 `date` 和 `period`，脚本会优先使用 `date`。

---

## 分析维度矩阵

| # | 脚本 | 功能 | 输入 | 输出 |
|---|------|------|------|------|
| D1 | `extract_alarm_events.py` | 报警事件提取 + 传导链追踪 | PLC 日志 | `alarm_analysis_report_<date>.md` |
| D2 | `identify_fault_phenomena.py` | 7类故障现象智能识别 | PLC 日志 | `fault_phenomena_report_<date>.md` |
| D3 | `trace_root_cause_layers.py` | 四层根因分层溯源 | PLC 日志 + D1事件 | `root_cause_layers_<date>.md` |
| D4 | `analyze_fault_correlation.py` | 故障关联分析 + 假象区分 | PLC 日志 + D1事件 | `fault_correlation_<date>.md` |
| D5 | `match_historical_faults.py` | 历史故障相似匹配 | PLC 日志 + 历史案例库 | `historical_match_<date>.md` |
| D6 | `quantify_root_cause_credibility.py` | 根因可信度五因子量化 | PLC 日志 + D1事件 | `credibility_ranking_<date>.md` |
| D7 | `review_fault_closure.py` | 失效闭环复盘 | 预测JSON + 实际根因 | `closure_review_<date>.md` |

---

## 工作流程

### 通用流程

```mermaid
flowchart TD
    U["👤 用户输入"] --> P["📅 解析日期/时间范围"]
    P --> C{"选择分析维度"}
    C -->|"基础分析"| D1["D1: 报警事件提取"]
    C -->|"现象排查"| D2["D2: 故障现象识别"]
    C -->|"深度溯源"| D3["D3: 根因分层溯源"]
    C -->|"关联挖掘"| D4["D4: 故障关联分析"]
    C -->|"经验复用"| D5["D5: 历史相似匹配"]
    C -->|"决策辅助"| D6["D6: 可信度量化"]
    C -->|"持续改进"| D7["D7: 闭环复盘"]
    D1 --> REPORT["📄 按模板生成 Markdown 报告"]
    D2 --> REPORT
    D3 --> REPORT
    D4 --> REPORT
    D5 --> REPORT
    D6 --> REPORT
    D7 --> REPORT
    REPORT --> PDF["📕 自动转 PDF（A4/含样式）"]
```

### 步骤 1: 确认时间范围

从用户输入中提取日期或时间范围，解析为实际日志日期列表。
如果解析失败，提示用户补充更明确的日期范围。

### 步骤 2: 选择分析维度

根据用户意图选择对应的分析脚本（可组合多个）：

```bash
# D1: 基础报警事件提取（默认）
python3 skills/root-cause-analysis/scripts/extract_alarm_events.py --date 2026-02-19

# D2: 故障现象智能识别
python3 skills/root-cause-analysis/scripts/identify_fault_phenomena.py --date 2026-02-19

# D3: 多维度根因分层溯源
python3 skills/root-cause-analysis/scripts/trace_root_cause_layers.py --date 2026-02-19

# D4: 故障关联分析
python3 skills/root-cause-analysis/scripts/analyze_fault_correlation.py --date 2026-02-19

# D5: 历史故障相似匹配（首次需构建索引）
python3 skills/root-cause-analysis/scripts/match_historical_faults.py --build-index
python3 skills/root-cause-analysis/scripts/match_historical_faults.py --date 2026-02-19

# D6: 根因可信度量化
python3 skills/root-cause-analysis/scripts/quantify_root_cause_credibility.py --date 2026-02-19

# D7: 失效闭环复盘
python3 skills/root-cause-analysis/scripts/review_fault_closure.py \
    --prediction-json /data/credibility_ranking_20260219.json \
    --actual-root-cause "安全光幕被操作员误触发" \
    --resolution-time "2m30s" \
    --feedback-notes "复位后恢复，增加警示标识"
```

### 步骤 3: 输出结论

按照统一报告模板（`reference/report_template.md`）生成结构化 Markdown 报告，并自动转换为 PDF。

**报告输出格式**（所有维度统一遵循）：

| 章节 | 内容 | 格式约定 |
|------|------|----------|
| 📊 **主标题** | 报告日期 + 报告主题（如"PLC 产线报警根因分析结论"） | `# 📊 2026-03-15 PLC 产线报警根因分析结论` |
| **总体概览** | 关键指标汇总表（异常事件总数 / ERROR 级别 / 独立报警信号） + 1–2 句小结 | 表格 + 加粗关键结论 |
| 🔴 **核心事件分类** | 按严重度/占比降序排列的分类（安全光幕类 / PLC 通信故障 / 机器人故障 / 工艺设备类等） | `## 🔴 核心 ERROR 事件分类` → `### 一、分类名称（**说明**）` |
| 🎯 **优先处理建议** | 按 P0→P3 优先级排序的行动项表格 | `| 🔴 P0 | 行动项 | 负责方向 |` |

**模板填写约定**：

- 关键词强调统一用 **加粗**；因果/时序链路统一用 → 连接
- 信号/故障编号保留括号形式，如（517/518/519）
- 优先级颜色圆点：🔴 P0 = 严重/立即处理 | 🟠 P1 = 高/尽快处理 | 🟡 P2 = 中/计划处理 | 🟢 P3 = 低/观察跟踪
- "传导链路"使用引用块 `>` 呈现，每条链路一行

> 完整模板及填写说明参见 `skills/root-cause-analysis/reference/report_template.md`。

生成后的 `.md` 报告自动通过 `md2pdf.py` 转换为 A4 PDF，保留所有样式（优先级色标、Mermaid 图表、表格格式）。

---

## D2: 故障现象智能识别（identify_fault_phenomena.py）

基于 PLC 时序数据，自动识别 **7 类失效现象**：

| 检测类型 | 检测逻辑 | 关键参数 |
|----------|----------|----------|
| 🔄 设备卡顿 | 短时间窗口内同一设备状态反复切换（Running 0↔1 震荡） | 窗口=10s, 翻转≥3次 |
| ⏯️ 启停异常 | 启动后极短时间即停止，或停止间隔异常 | 最小运行<5s |
| 📐 参数偏移 | 关键数值型状态趋势变化 | 滑动窗口均值偏离>2σ |
| 🌊 间歇性故障 | 报警后短时间内自恢复，且反复出现 | 自恢复<30s, 24h≥3次 |
| 👻 隐性失效 | 无显式报警但 Running=0、产线停滞 | 停滞>60s, 无 ERROR |
| 🐢 节拍变慢 | 相邻两次步序变更的时间间隔增大 | 间隔>历史均值+2σ |
| 📉 良率关联 | OK/NG计数变化与设备状态变更关联 | NG率与状态变更时间关联 |

**使用示例**：

```bash
# 分析单日
python3 skills/root-cause-analysis/scripts/identify_fault_phenomena.py --date 2026-05-20

# 分析月份范围
python3 skills/root-cause-analysis/scripts/identify_fault_phenomena.py --period "2026年5月"

# 自定义输出
python3 skills/root-cause-analysis/scripts/identify_fault_phenomena.py --date 2026-05-20 --output my_report.md
```

**输出**:
- `data/fault_phenomena_report_<date>.md` — 各类现象分类统计 + 时间线
- `data/fault_phenomena_metrics_<date>.json` — 结构化指标

---

## D3: 多维度根因分层溯源（trace_root_cause_layers.py）

按 **四层模型** 分层定位故障根因：

| 层级 | 检测内容 | 关键词/模式 |
|------|----------|------------|
| 🔩 **硬件层** | 电机、传感器、阀门、线路老化、模块故障 | 电机/传感器/继电器/光幕/伺服... |
| 📐 **参数层** | 工艺参数漂移、PLC参数配置错误、上位机参数误修改 | 参数/配置/阈值/偏移/步序... |
| ⚙️ **工况层** | 负载过高、工序匹配异常、启停频次异常 | 负载/满料/过载/工序/节拍... |
| 🔧 **运维层** | 保养逾期、配件老化、调试不当 | 保养/维修/老化/磨损/校准... |

**分层逻辑**:

1. 对每条报警信号调用 `classify_alarm_category()` 做初分类
2. 在前后各20行上下文窗口中搜索分层证据
3. 为每个分层计算证据强度分数（0-1）
4. 构建根因树：现象 → 直接原因(层) → 根本原因(层)

**输出**:
- `data/root_cause_layers_<date>.md` — 分层根因分析报告（含根因树 Mermaid 图）
- `data/root_cause_layers_<date>.json`

---

## D4: 故障关联分析（analyze_fault_correlation.py）

挖掘多源数据关联关系，区分真假故障：

| 故障类型 | 判定逻辑 |
|----------|----------|
| 🔵 **单一故障** | 独立报警信号，无前后关联事件 |
| 🔴 **连锁故障** | 120s 窗口内 A→B→C 传导链（按 STATUS_PATTERNS 追踪） |
| 🟣 **批量共性故障** | 相同报警类型在多工站5分钟内同时出现 |
| ⚪ **假象故障** | 报警时步序处于等待/换型且无后续状态变化 → MES 假象 |
| 🟤 **误告警** | 报警信号持续 <1s 且无任何状态传导 |

**输出**:
- `data/fault_correlation_<date>.md` — 关联分析报告（含共现矩阵、传导图）
- `data/fault_correlation_<date>.json`

---

## D5: 历史故障相似匹配（match_historical_faults.py）

基于规则+统计算法匹配历史同类故障：

**四层匹配策略**：

| 层级 | 算法 | 权重 |
|------|------|------|
| ERROR 码精确匹配 | 直接查找 | 优先 |
| 报警描述匹配 | Jaccard 相似度 >0.6 | 次优先 |
| 时序序列匹配 | 编辑距离比对状态序列 | 加权 |
| 上下文匹配 | 步序 + 工站相似度 | 加权 |

**历史案例库**：
- 扫描 `data/alarm_analysis_final_summary_*.md` 构建案例索引
- 存储于 `data/fault_case_index.json`

**首次使用需构建索引**：
```bash
python3 skills/root-cause-analysis/scripts/match_historical_faults.py --build-index
```

**输出**:
- `data/historical_match_<date>.md` — Top-N 相似案例及复用建议
- `data/fault_case_index.json` — 增量更新的案例库

---

## D6: 根因可信度量化（quantify_root_cause_credibility.py）

对多个潜在根因进行五因子加权概率排序：

| 因子 | 权重 | 计算方式 |
|------|------|----------|
| 🧾 证据充分度 | 30% | 支持该根因的证据数量 / 总证据数 |
| 🔗 因果完整性 | 25% | 传导链条完整度（根因→后果跳数连贯性） |
| 📊 历史频率 | 20% | 该类型根因在历史案例库中的出现频率 |
| ⏱️ 时间一致性 | 15% | 根因事件与后果的时间差合理性 |
| 🪒 排他性 | 10% | 是否存在更简单的替代解释（奥卡姆剃刀） |

**使用示例**：
```bash
python3 skills/root-cause-analysis/scripts/quantify_root_cause_credibility.py --date 2026-05-20
```

**输出**:
- `data/credibility_ranking_<date>.md` — 排序根因列表 + 概率分数 + 置信区间 + 证据清单
- `data/credibility_ranking_<date>.json`

---

## D7: 失效闭环复盘（review_fault_closure.py）

故障修复后自动复盘分析准确性，持续优化模型：

**工作流程**:
1. 接收"预测根因"（来自 D6 的 JSON）和"实际根因"（用户反馈/维修记录）
2. 对比预测 vs 实际，计算准确率
3. 记录故障全生命周期：首次异常→报警→诊断→修复→恢复
4. 更新 `data/fault_case_index.json` 加入反馈案例
5. 输出复盘报告：准确率、遗漏因素、改进建议

**使用示例**：
```bash
python3 skills/root-cause-analysis/scripts/review_fault_closure.py \
    --prediction-json data/credibility_ranking_20260520.json \
    --actual-root-cause "安全光幕被操作员误触发" \
    --resolution-time "2m30s" \
    --feedback-notes "复位后恢复，增加警示标识"
```

**输出**:
- `data/closure_review_<date>.md`
- 更新后的 `data/fault_case_index.json`

---

## 典型场景推荐

### 场景A: 突发停机 → 快速定位根因

```bash
# Step 1: 提取报警事件
python3 skills/root-cause-analysis/scripts/extract_alarm_events.py --date 2026-05-20

# Step 2: 分层溯源
python3 skills/root-cause-analysis/scripts/trace_root_cause_layers.py --date 2026-05-20

# Step 3: 量化可信度
python3 skills/root-cause-analysis/scripts/quantify_root_cause_credibility.py --date 2026-05-20
```

### 场景B: 同类故障反复出现 → 历史匹配

```bash
# Step 1: 识别故障现象
python3 skills/root-cause-analysis/scripts/identify_fault_phenomena.py --date 2026-05-20

# Step 2: 匹配历史案例
python3 skills/root-cause-analysis/scripts/match_historical_faults.py --date 2026-05-20

# Step 3: 量化可信度
python3 skills/root-cause-analysis/scripts/quantify_root_cause_credibility.py --date 2026-05-20
```

### 场景C: 修复后 → 闭环复盘

```bash
python3 skills/root-cause-analysis/scripts/review_fault_closure.py \
    --prediction-json data/credibility_ranking_20260520.json \
    --actual-root-cause "机器人4 Unload夹具传感器误触发" \
    --resolution-time "15m" \
    --feedback-notes "拆检发现夹具传感器接头松动，紧固后恢复正常"
```

---

## 脚本目录结构

```
skills/root-cause-analysis/
├── SKILL.md                              # 本文件
├── reference/
│   └── report_template.md                # 统一报告输出模板
└── scripts/
    ├── common_utils.py                   # 公共工具模块（日志解析/日期处理/报警分类）
    ├── extract_alarm_events.py           # D1: 报警事件提取与时间线分析
    ├── identify_fault_phenomena.py       # D2: 故障现象智能识别
    ├── trace_root_cause_layers.py        # D3: 多维度根因分层溯源
    ├── analyze_fault_correlation.py      # D4: 故障关联分析
    ├── match_historical_faults.py        # D5: 历史故障相似匹配
    ├── quantify_root_cause_credibility.py# D6: 根因可信度量化
    ├── review_fault_closure.py           # D7: 失效闭环复盘
    └── md2pdf.py                         # Markdown → PDF 转换工具
```

---

## 返回数据结构（D1: extract_alarm_events.py）

`analyze_date` 工具调用成功后返回的 JSON 包含以下字段：

```json
{
  "result": true,
  "date": "2026-02-19",
  "conclusion": "... (中间摘要 Markdown 文本) ...",
  "raw_md": "/data/alarm_analysis_report_2026-02-19.md",
  "md": "/data/alarm_analysis_summary_2026-02-19.md",
  "final_md": "/data/alarm_analysis_final_summary_2026-02-19.md",
  "pdf": "/data/alarm_analysis_final_summary_2026-02-19.pdf",
  "metrics": {
    "total_events": 26,
    "error_events": 26,
    "alarm_signals": 0
  }
}
```

## Markdown 转 PDF

所有分析维度生成的 Markdown 报告均遵循统一模板格式（`reference/report_template.md`），可使用 `md2pdf.py` 转换为 A4 PDF：

```bash
python3 skills/root-cause-analysis/scripts/md2pdf.py <input_report>.md <output_report>.pdf
```

**MD → PDF 转换流程**：

1. 读取 Markdown 报告（须符合 `report_template.md` 定义的章节结构）
2. 通过 `markdown2` 将 MD 转为 HTML（启用表格、代码块、脚注等扩展）
3. 注入 Mermaid.js 容器，渲染流程图/时序图为矢量图
4. 注入优先级样式（badge 色标 + 表格行高亮），根据 🔴P0/🟠P1/🟡P2/🟢P3 自动着色
5. 使用 Playwright + Chromium 无头浏览器渲染为 A4 PDF（含背景色、页眉样式）

**行为说明**：

- 每次成功生成 `.md` 报告后，服务会立即调用 `md2pdf.py` 将其转换为 PDF（A4、含背景）。
- 生成的 PDF 文件路径会记录在工具返回或服务日志中。
- 若转换因环境问题失败，系统会将错误写入日志并保留 `.md` 报告，运维可手动运行转换命令进行补救。

> 注意：在某些受限或无沙箱的 Linux 容器中，Chromium 可能需要额外的系统库（例如 `libnss3`、`libx11`、`libxss1` 等）。请根据运行环境补装对应依赖。

## 注意事项

1. 所有脚本支持自然语言时间范围，并尝试将表达式解析为实际日志日期
2. 分析脚本可能需要数秒到数十秒完成，请耐心等待
3. 若查询范围内某天日志缺失，将提示缺失日期并继续分析可用日志
4. 分析报告会保存到 `data/` 目录，并可在结果中返回简要结论
5. 不要直接使用 `read_file` 读取原始日志文件（`data/Log/Log/*.log`），日志可能包含非 UTF-8 编码字节
6. 首次使用 D5（历史匹配）前需运行 `--build-index` 构建案例索引
7. D7（闭环复盘）依赖 D6 生成的预测 JSON 文件