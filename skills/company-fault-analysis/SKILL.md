---
name: company-fault-analysis
description: '【必须包含客户公司名才能触发】按客户公司对工业设备故障/生产数据 Excel (.xlsx) 进行多维度专业分析并生成 Markdown 报告。当前支持两家客户公司，各自有独立的数据、脚本与分析维度：安道拓（触发词「安道拓」，故障/报警日志挖掘，L0-L6 共 7 维度）、海力（触发词「海力」，三台设备生产/质量工程分析，H0-H6 共 7 维度）。CRITICAL: 本技能仅在用户消息包含某个客户公司的触发词（「安道拓」或「海力」）时才会被激活；缺少公司触发词时，即使出现故障/报警/MTBF/氦检等词也绝不触发。命中公司后，用统一工具 run_company_analysis(company, analysis_type) 运行对应公司子目录下的分析脚本。'
argument-hint: '[公司名(安道拓/海力) + 分析维度 或 Excel文件路径]'
user-invocable: true
disable-model-invocation: false
---

# 🏭 客户公司故障/设备数据分析技能 (Company Fault & Equipment Analysis)

> **领域定位**：一个技能，多家客户公司。每家客户公司在本技能下拥有独立子目录
> （`adient/`、`haili/`），存放各自的数据、分析脚本与领域约定，从不同维度做专业分析。
> 新增客户公司时，只需新建一个子目录 + 在 `tools/company_analysis.py` 的
> `COMPANY_REGISTRY` 注册一条映射，无需新增独立技能或子 Agent。

## 目录结构

```
company-fault-analysis/
├── SKILL.md                ← 本文件（统一入口 + 路由说明）
├── adient/                 ← 安道拓（Adient）：故障/报警日志挖掘
│   ├── data/               ← 默认数据（故障信息.xlsx）
│   ├── references/
│   └── scripts/            ← 7 个分析脚本（L0-L6）
└── haili/                  ← 海力（Haili）：三台设备生产/质量工程分析
    ├── data/               ← 默认数据（工序1/15/18 三个 Excel）
    └── scripts/            ← 7 个分析脚本（H0-H6）
```

---

## 🎯 路由总则：先定公司，再定维度

> ⚠️ **强制前置条件**：用户消息中**必须包含某个客户公司的触发词**，本技能才会激活，
> 并据此选择对应公司子目录。缺少公司触发词时，本技能不激活。

```
用户消息
  ├── 包含 "安道拓" ?  → ✅ company=adient，进入 L 维度匹配
  ├── 包含 "海力"   ?  → ✅ company=haili，进入 H 维度匹配
  └── 都不包含        → ❌ 不激活（即使含"故障/报警/MTBF/氦检"等词）
```

| 客户公司 | 触发词（Gate Keeper） | company 代号 | 维度码 | 领域侧重 |
|----------|----------------------|--------------|--------|----------|
| 安道拓（Adient） | `安道拓` | `adient` | L0-L6 | 汽车零部件产线故障/报警日志多维挖掘 |
| 海力（Haili） | `海力` | `haili` | H0-H6 | 三台设备生产/质量工程分析（CT、氦检、噪音、SPC） |

> ❌ 英文名（如 `Adient`）不作为触发词，必须使用中文公司名。

---

## 🚀 统一运行方式

命中公司与维度后，统一调用工具（推荐）：

```
run_company_analysis(company="<adient|haili>", analysis_type="<维度码>", excel_path="")
```

- `company`：`adient` 或 `haili`（也接受中文 `安道拓`/`海力`）。
- `analysis_type`：维度码（安道拓 L0-L6，海力 H0-H6）；留空则运行该公司默认全维度分析。
- `excel_path`：留空则使用该公司 `data/` 下的默认数据；提供路径则分析指定文件。

工具会执行对应公司子目录下的脚本，并将生成的 Markdown 报告全文直接返回。

---

# ═══════════════════════════════════════
# 客户公司一：安道拓（Adient）— L0-L6
# ═══════════════════════════════════════

> **领域定位**：汽车零部件制造产线的设备故障/报警日志多维挖掘，支持 7 个分析维度。
> **触发前提**：用户消息必须包含 `安道拓`。

## 安道拓 · 核心能力

- 🏭 **工位维度**：故障分布、高频工位、工位故障模式
- 🚨 **报警维度**：高频报警、报警分类、报警共现关联
- ⏰ **时间维度**：日趋势、小时分布、周期性模式、移动平均预测
- ⏱️ **时长维度**：MTTR 统计、时长区间分布、长尾异常识别
- 📍 **PLC 维度**：高频 PLC 点位、PLC-工位关联、故障传播路径
- 📊 **可靠性维度**：MTBF / MTTR / 可用性计算
- 🔗 **关联维度**：报警共现矩阵、关联规则挖掘、根因推断

## 安道拓 · Excel 数据列

| 列名 | 说明 | 示例 |
|------|------|------|
| **工位** | 故障发生的工位/站点 | OP15, OP70, OP120 |
| **报警信息** | 报警描述文本 | OP15-2_RFID读写头故障 |
| **PLC位置** | PLC 地址/点位 | DB10.DBX100.0 |
| **开始时间** | 故障开始时间 (datetime) | 2026-06-10 08:30:00 |
| **结束时间** | 故障结束时间 (datetime) | 2026-06-10 08:35:00 |

## 安道拓 · 维度码与脚本

| 维度码 | 脚本 | 分析维度 | 触发词（需同时含"安道拓"） |
|--------|------|----------|----------|
| **L0** | [`adient/scripts/analyze.py`](./adient/scripts/analyze.py) | **全维度综合分析**（默认） | 未指定具体维度；"分析"、"报告"、"看看" |
| **L1** | [`adient/scripts/station_deep.py`](./adient/scripts/station_deep.py) | 工位深度分析 | "工位"、"station"、"站"、"工位对比" |
| **L2** | [`adient/scripts/alarm_correlation.py`](./adient/scripts/alarm_correlation.py) | 报警关联分析 | "关联"、"相关性"、"共现"、"根因" |
| **L3** | [`adient/scripts/time_pattern.py`](./adient/scripts/time_pattern.py) | 时间模式分析 | "趋势"、"周期"、"预测"、"高峰"、"时段" |
| **L4** | [`adient/scripts/reliability.py`](./adient/scripts/reliability.py) | 可靠性分析 (MTBF/MTTR) | "MTBF"、"MTTR"、"可靠性"、"可用性" |
| **L5** | [`adient/scripts/alarm_classify.py`](./adient/scripts/alarm_classify.py) | 报警分类与帕累托 | "分类"、"帕累托"、"二八"、"ABC" |
| **L6** | [`adient/scripts/plc_deep.py`](./adient/scripts/plc_deep.py) | PLC 深度分析 | "PLC"、"点位"、"传播"、"信号" |

### 安道拓各维度要点

各维度分析脚本运行完毕后，在 `adient/data/` 下生成对应 `.md` 报告。
**完成报告后必须调用 `md2pdf.py` 将 MD 转为 PDF**（见下方 "Markdown 转 PDF" 章节）。

- **L0 全维度**：总览 → 工位排名 → 报警 Top20 → 时间分布 → 时长统计 → PLC 关联 → 综合洞察。数据量 <10 万行全量；10-50 万行自动采样并提示；>50 万行拒绝并建议缩小范围。列名自动识别多种变体。
- **L1 工位深度**：各工位频次占比、独有 Top5 报警画像、时长分布对比、工位间传递关系、风险评分。工位数=1 时仅做单工位画像。
- **L2 报警关联**：共现矩阵、关联规则（支持度/置信度/提升度）、高频组合、根因推断。报警类型 <5 时提示意义有限。
- **L3 时间模式**：日趋势 + 7 日移动平均、小时分布（班次交接高峰）、工作日/周末对比、按周趋势、线性预测。跨度 <1 天仅做小时分布。
- **L4 可靠性**：整体 MTBF/MTTR、可用性、各工位对比、按天 MTBF 趋势。有效时长记录 <10 条时终止。
- **L5 报警分类/帕累托**：关键词自动分类、占比排名、帕累托 80/20、ABC 分类。
- **L6 PLC 深度**：高频点位排名、点位-工位矩阵、传播链推断、点位报警分布、传播热力图。PLC 数据 <10% 时终止。

## 安道拓 · 调用示例

```
run_company_analysis(company="adient", analysis_type="L0")   # 全维度（默认）
run_company_analysis(company="adient", analysis_type="L1")   # 工位深度
run_company_analysis(company="adient", analysis_type="L4")   # MTBF/MTTR
run_company_analysis(company="adient", analysis_type="L0", excel_path="/path/to/custom.xlsx")
```

底层命令行参考（开发者手动执行）：

```bash
python ./adient/scripts/analyze.py --input "./adient/data/故障信息.xlsx" --output "./adient/data/故障分析报告.md"
python ./adient/scripts/station_deep.py --input "./adient/data/故障信息.xlsx" --output "./adient/data/工位深度分析.md"
python ./adient/scripts/alarm_correlation.py --input "./adient/data/故障信息.xlsx" --output "./adient/data/报警关联分析.md"
python ./adient/scripts/time_pattern.py --input "./adient/data/故障信息.xlsx" --output "./adient/data/时间模式分析.md"
python ./adient/scripts/reliability.py --input "./adient/data/故障信息.xlsx" --output "./adient/data/可靠性分析.md"
python ./adient/scripts/alarm_classify.py --input "./adient/data/故障信息.xlsx" --output "./adient/data/报警分类分析.md"
python ./adient/scripts/plc_deep.py --input "./adient/data/故障信息.xlsx" --output "./adient/data/PLC深度分析.md"
```

---

# ═══════════════════════════════════════
# 客户公司二：海力（Haili）— H0-H6
# ═══════════════════════════════════════

> **领域定位**：海力客户三台核心设备的生产/质量工程分析，支持 7 个分析维度。
> **触发前提**：用户消息必须包含 `海力`。

## 海力 · 三台设备

| 工序 | 设备名称 | 数据文件 | 理论 CT | 仓位 | 关键指标 |
|------|----------|----------|---------|------|----------|
| 工序1 | 壳体压销机 | `工序1壳体压销.xlsx` | 25s | 1 | CT 节拍、停机、压机质量 |
| 工序15 | 整机氦检设备 | `工序15整机氦检.xlsx` | 50s | 2 | 泄露率、合格率、真空度、压力参数 |
| 工序18 | 电机噪音检测 | `工序18出荷-J.xlsx` | 80s | 3 | CT 节拍、停机、出荷质量 |

## 海力 · 维度码与脚本

| 维度码 | 脚本 | 分析维度 | 触发词（需同时含"海力"） |
|--------|------|----------|----------|
| **H0** | [`haili/scripts/analyze.py`](./haili/scripts/analyze.py) | **全维度综合分析**（默认） | 未指定具体维度；"分析"、"报告" |
| **H1** | [`haili/scripts/pin_press_analysis.py`](./haili/scripts/pin_press_analysis.py) | 壳体压销专项 | "压销"、"壳体"、"pin press"、"工序1" |
| **H2** | [`haili/scripts/helium_leak_analysis.py`](./haili/scripts/helium_leak_analysis.py) | 整机氦检专项 | "氦检"、"泄露"、"helium"、"工序15" |
| **H3** | [`haili/scripts/motor_noise_analysis.py`](./haili/scripts/motor_noise_analysis.py) | 电机噪音专项 | "电机"、"噪音"、"motor"、"出荷"、"工序18" |
| **H4** | [`haili/scripts/stoppage_classification.py`](./haili/scripts/stoppage_classification.py) | 停机分级分析 | "停机分级"、"停机分类"、"微小停机" |
| **H5** | [`haili/scripts/quality_defect_analysis.py`](./haili/scripts/quality_defect_analysis.py) | 质量缺陷分析 | "NG率"、"不良率"、"质量分析"、"缺陷" |
| **H6** | [`haili/scripts/parameter_correlation.py`](./haili/scripts/parameter_correlation.py) | 参数关联分析 | "参数关联"、"相关性"、"皮尔逊" |

### 海力各维度要点

各维度分析脚本运行完毕后，在 `haili/data/` 下生成对应 `.md` 报告。
**完成报告后必须调用 `md2pdf.py` 将 MD 转为 PDF**（见下方 "Markdown 转 PDF" 章节）。

- **H0 全维度**：三台设备综合概览 + 各设备深度分析 + 跨设备根因对比 + 三级改善建议 + 预期收益。输入为整个 `data/` 目录。
- **H1 壳体压销**：CT 8 级精细分布（设计 25s）、压机参数（压力/位移/温度）、CT-参数交叉关联、时间趋势、停机、深度根因、改善建议、预期收益（9 大章节）。
- **H2 整机氦检**：泄露率统计与分布、合格率、真空度、压力参数、捡大漏、时间趋势、根因、改善建议、预期收益。
- **H3 电机噪音**：CT 统计与精细分布（设计 80s）、时间趋势、停机、产量、出荷质量结果、根因、改善建议、预期收益。
- **H4 停机分级**：基于理论 CT + 仓位的 5 级停机分类（正常/微小/短停/中停/重大）+ Mermaid 饼图 + 严重度评估。输入为 `data/` 目录。
- **H5 质量缺陷**：工序1 压机数据 sheet + 工序18 出荷数据 sheet 的 OK/NG 统计、参数分布、OK 品 SPC 基线、指标趋势。输入为 `data/` 目录。
- **H6 参数关联**：皮尔逊相关矩阵、OK/NG 品关键参数对比、参数-NG 率关联、高相关参数对（|r|>0.7）识别、数据驱动改善方向。输入为 `data/` 目录。

## 海力 · 报告标准结构（所有报告强制遵循）

> ⚠️ 所有海力报告必须遵循 9 大章节，杜绝简化为 Excel 级别统计。

| 序号 | 章节 | 内容要求 |
|------|------|----------|
| 1 | 数据概览 | 数据源、行列数、时间范围、关键参数列识别 |
| 2 | 核心指标统计 | CT/泄露率/NG率的均值/中位/分位/标准差/变异系数 |
| 3 | 多级区间分布 | 基于设计节拍的精细分段（见下），含占比与可视化 |
| 4 | 参数分布分析 | rich sheet 工艺参数（压力/位移/温度/噪音）完整分布 |
| 5 | 交叉关联分析 | CT 与参数皮尔逊相关、OK/NG 品参数对比 |
| 6 | 时间趋势分析 | 按小时/天聚合趋势，标注异常时段 |
| 7 | 🔍 深度根因分析 | 数据驱动根因推断，多维交叉验证，量化影响 |
| 8 | 💡 改善建议 | 短期(1-2周)/中期(1-3月)/长期(3-6月)三级 |
| 9 | 📊 预期收益评估 | 量化 CT 优化收益(年化增产) + 质量提升收益(年减 NG) |

### CT 精细分段标准（禁止用 ≥500s 起步的粗粒度）

**工序1 壳体压销（设计 25s）**：<25s 正常 / 25-60s 正常波动 / 60-300s 微小延迟 / 300-600s 短停 / 600-900s 中停A / 900-1800s 中停B / 1800-3600s 长停 / >3600s 重大停机。

**工序15 整机氦检（设计 50s，2 仓位）**：<50s 正常 / 50-100s 正常波动 / 100-300s 微小延迟 / 300-600s 短停 / 600-1800s 中停 / >1800s 重大停机。

**工序18 电机噪音（设计 80s，3 仓位）**：<80s 正常 / 80-160s 正常波动 / 160-300s 微小延迟 / 300-600s 短停 / 600-1800s 中停 / >1800s 重大停机。

### Rich Sheet 利用原则

- 工序1：必须加载 `压机数据` sheet，分析压力/位移/温度与 CT、NG 率关联。
- 工序15：必须利用氦检压力/腔体压力/真空度等参数多维分析。
- 工序18：必须加载 `出荷数据` sheet，分析噪音/电流/功率等最多 27 个测试参数。
- 所有设备：必须输出 OK/NG 品参数对比，识别 NG 品参数特征。

## 海力 · 调用示例

```
run_company_analysis(company="haili", analysis_type="H0")   # 全维度（默认）
run_company_analysis(company="haili", analysis_type="H2")   # 整机氦检
run_company_analysis(company="haili", analysis_type="H4")   # 停机分级
run_company_analysis(company="haili", analysis_type="H5")   # 质量缺陷
```

底层命令行参考（注意：H4/H5/H6 使用 `--input_dir`/`--output_dir` 目录级参数）：

```bash
python ./haili/scripts/analyze.py --input "./haili/data" --output "./haili/data/海力故障分析报告.md"
python ./haili/scripts/pin_press_analysis.py --input "./haili/data/工序1壳体压销.xlsx" --output "./haili/data/壳体压销分析报告.md"
python ./haili/scripts/helium_leak_analysis.py --input "./haili/data/工序15整机氦检.xlsx" --output "./haili/data/整机氦检分析报告.md"
python ./haili/scripts/motor_noise_analysis.py --input "./haili/data/工序18出荷-J.xlsx" --output "./haili/data/电机噪音分析报告.md"
python ./haili/scripts/stoppage_classification.py --input_dir "./haili/data" --output_dir "./haili/data"
python ./haili/scripts/quality_defect_analysis.py --input_dir "./haili/data" --output_dir "./haili/data"
python ./haili/scripts/parameter_correlation.py --input_dir "./haili/data" --output_dir "./haili/data"
```

---

## 📕 Markdown 转 PDF（供前端下载）

所有分析维度生成 Markdown 报告后，**必须**将报告转换为 PDF 供前端用户下载。

**工作流**：

1. 调用 `run_company_analysis(company, analysis_type)` 工具函数
2. 工具函数**自动将报告保存到 `data/` 目录并转换为 PDF**（与 root-cause-analysis 相同的流程）
3. 无需手动执行 shell 命令——`run_company_analysis` 内部自动调用 `md2pdf.py` 完成转换
4. 服务端 `on_tool_end` 检测到工具输出中的 `md`/`pdf` 路径后，**自动**构造下载链接返回前端

### 各维度输出文件对照表

`run_company_analysis` 会将报告统一保存到 `data/` 目录下，文件名格式为：

`company_{公司}_{维度码}_{日期}.md` （如 `company_adient_L0_20260721.md`）

| 公司 | 维度码 | 内容描述 |
|------|--------|----------|
| 安道拓 | L0 | 全维度故障分析 |
| 安道拓 | L1 | 工位深度分析 |
| 安道拓 | L2 | 报警关联分析 |
| 安道拓 | L3 | 时间模式分析 |
| 安道拓 | L4 | 可靠性分析 |
| 安道拓 | L5 | 报警分类分析 |
| 安道拓 | L6 | PLC深度分析 |
| 海力 | H0 | 海力全维度故障分析 |
| 海力 | H1 | 壳体压销分析 |
| 海力 | H2 | 整机氦检分析 |
| 海力 | H3 | 电机噪音分析 |
| 海力 | H4 | 停机分级分析 |
| 海力 | H5 | 质量缺陷分析 |
| 海力 | H6 | 参数关联分析 |

### 返回数据结构

服务端 `on_tool_end` 检测到工具输出中包含 `md` / `pdf` 路径后，自动构造
`/download?filename=xxx` 下载链接返回前端。

工具返回 **纯 Markdown 报告**，末尾以 HTML 注释嵌入 JSON 元数据（对 LLM 不可见）：

```text
# 故障分析报告 — 安道拓 L0 全维度
## 分析概述
...（完整 Markdown 报告内容）...

## 📥 报告下载
- 📄 Markdown：`/data/company_adient_L0_20260721.md`
- 📕 PDF：`/data/company_adient_L0_20260721.pdf`

<!-- REPORT_META
{"result": true, "md": "/data/company_adient_L0_20260721.md", "pdf": "/data/company_adient_L0_20260721.pdf"}
-->
```

> **说明**：LLM Agent 只看到干净的 Markdown，可以自由地呈现、总结、格式化。
> HTML 注释中的 JSON 由服务端 `_parse_tool_output` 自动提取，用于构造前端下载按钮。
> 服务端 `/download` 端点固定从 `data/` 目录查找文件，因此
> `run_company_analysis` 会将报告统一保存到 `data/` 下，确保下载链接可用。

**MD → PDF 转换流程**（与 root-cause-analysis 技能同一套增强版管线）：

1. `markdown2` 将 MD 转为 HTML（表格/代码块/脚注扩展）
2. 注入 Mermaid.js 容器，渲染流程图/饼图为矢量图
3. 注入优先级样式（🔴P0/🟠P1/🟡P2/🟢P3 badge 色标 + 行高亮）
4. Playwright + Chromium 无头浏览器渲染为 A4 PDF（含背景色、页眉页脚）

若转换失败，检查 Chromium 依赖或手动执行补救命令。

## 依赖环境

Python 3.8+，纯标准库 + `openpyxl`：

```bash
pip install openpyxl
```

## 注意事项

- 先按公司触发词选定 `company`，再匹配维度码；两步都命中才运行脚本。
- 未提供 `excel_path` 时使用各公司 `data/` 下默认数据。
- 报告时间为原始数据时间，不做时区转换。
- 各专项脚本均可独立运行，不依赖全维度脚本。
- 产能/OEE（6 大损失）分析属于独立的 capacity-analysis 技能，不在本技能范围内。
