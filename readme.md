# DeepAgent 工业数据底座 — 企业全维度智能分析系统

基于 [langchain-ai/deepagents](https://github.com/langchain-ai/deepagents) 开源框架构建的
多 Agent 协作系统，定位为**工业数据底座**，覆盖企业经营全维度数据的智能分析与决策支持。

## 数据底座定位

本系统作为工业企业的统一数据智能层，数据覆盖范围远超 PLC 产线数据，涵盖企业运营的完整数据版图：

### 工厂运营五要素（人机料法环）
| 维度 | 覆盖数据域 | 示例数据 |
|------|-----------|---------|
| **人** (Man) | 人员效率、技能矩阵、班次考勤、工时统计 | 操作工节拍、班次产出对比、工时利用率 |
| **机** (Machine) | 设备状态、PLC日志、机器人精度、OEE | 设备综合效率、停机事件、预测性维护 |
| **料** (Material) | 物料追溯、来料质量、库存周转、BOM | 批次追溯、来料合格率、物料齐套率 |
| **法** (Method) | 工艺参数、SOP版本、配方管理、节拍基准 | 工艺参数CPK、标准工时、配方执行偏差 |
| **环** (Environment) | 温湿度、洁净度、能耗、安全事件 | 环境参数趋势、能耗分项计量、安全报警 |

### 核心业务价值链
| 业务域 | 覆盖范围 |
|--------|---------|
| **研发** | 产品设计数据、BOM结构、工程变更(ECN)、试产验证 |
| **制造工艺** | 工艺路线、标准工时、工艺参数、工装夹具寿命 |
| **生产** | 生产计划、工单执行、产线节拍、在制品(WIP)、异常事件 |
| **质量** | 来料检验(IQC)、过程检验(IPQC)、成品检验(OQC)、不良品分析、SPC |
| **物流** | 仓储管理、物料配送、成品入库、物流时效 |
| **厂房设施与能源** | 厂房布局、设施维护、能源消耗(水电气)、环境监控 |

### 职能管理数据
| 职能域 | 覆盖范围 |
|--------|---------|
| **财务** | 成本核算、预算执行、制造费用、ROI分析 |
| **采购** | 供应商绩效、采购订单、交付准时率、物料成本 |
| **人力资源** | 人员编制、技能培训、绩效评估、排班优化 |

### 数据底座架构
```
┌─────────────────────────────────────────────────────┐
│                   DeepAgent 智能分析层                │
│  根因分析 │ OEE分析 │ 质量分析 │ 预测 │ 异常检测 │ ... │
├─────────────────────────────────────────────────────┤
│                   统一数据底座 (Data Fabric)          │
│  ┌──────────┬──────────┬──────────┬──────────────┐  │
│  │ 生产数据  │ 质量数据  │ 设备数据  │ 能源/设施数据 │  │
│  ├──────────┼──────────┼──────────┼──────────────┤  │
│  │ 物流数据  │ 研发数据  │ 财务数据  │ 人力资源数据  │  │
│  ├──────────┼──────────┼──────────┼──────────────┤  │
│  │ 采购数据  │ 工艺数据  │ 物料数据  │ 环境/安全数据 │  │
│  └──────────┴──────────┴──────────┴──────────────┘  │
├─────────────────────────────────────────────────────┤
│  数据接入层：PLC │ MES │ ERP │ WMS │ QMS │ SCADA │ ... │
└─────────────────────────────────────────────────────┘
```

## 架构概览

```
用户请求 → FastAPI /chat
    ↓
主 Agent (create_deep_agent) — 工业数据底座智能调度层
    ├── SkillsMiddleware（渐进式披露技能系统）
    │   ├── skills/intent-classifier/SKILL.md       # 全维度意图识别
    │   ├── skills/root-cause-analysis/SKILL.md      # 根因分析
    │   ├── skills/capacity-analysis/SKILL.md        # 产能效益分析(OEE)
    │   ├── skills/analysis/SKILL.md                 # 通用数据分析
    │   └── skills/prediction/SKILL.md               # 预测建模
    ├── 子Agent: intent-classifier（全维度意图识别）
    ├── 子Agent: root-cause-analysis（根因分析）
    ├── 子Agent: capacity-analysis（产能效益分析）
    ├── 子Agent: query-complexity-classifier（查询复杂度判定）
    ├── 子Agent: text2sql / complex-query-extractor（自然语言→SQL）
    └── 子Agent: db-fetch（SQL执行与数据导出）
```

## 目录结构

```
deepagent_plc/
├── server.py                      # FastAPI 服务入口
├── requirements.txt               # Python 依赖
├── readme.md                      # 本文档
├── config/
│   └── llm_config.json            # LLM 模型配置
├── skills/
│   ├── intent-classifier/
│   │   └── SKILL.md               # 意图识别技能
│   └── root-cause-analysis/
│       ├── SKILL.md               # 根因分析技能
│       └── scripts/
│           └── extract_alarm_events.py  # PLC报警事件提取脚本
├── tools/
│   ├── __init__.py
│   └── alarm_tools.py             # 报警分析工具
└── data/
    ├── Log/                       # 日志文件目录（UTF-8 编码）
    └── alarm_analysis_report.txt  # 分析报告输出
```

## 处理流程

```
用户输入："帮我分析 2026-03-15 的报警日志"
    ↓
步骤1：主Agent 调用 intent-classifier 子Agent
    → 输出: {"intent": "root_cause_analysis", "confidence": "high", "params": {"date": "2026-03-15"}}
    ↓
步骤2：主Agent 判断意图为 root_cause_analysis
    → 调用 root-cause-analysis 子Agent
    ↓
步骤3：root-cause-analysis 子Agent 调用 analyze_date("2026-03-15") 工具
    → 查找 log_2026-03-15.log.* 日志文件
    → 运行 extract_alarm_events.py 脚本
    → 解析报告，提取根因结论
    ↓
步骤4：返回根因分析结论给用户
```

## 快速开始

### 1. 环境准备

```bash
# 创建虚拟环境
python -m venv venv

# 激活虚拟环境
# Windows:
venv\Scripts\activate
# Linux/Mac:
source venv/bin/activate

# 安装依赖
pip install -r requirements.txt
```

### 2. 配置 LLM

编辑 `config/llm_config.json`：

```json
{
  "model": "claude-sonnet-4-5",
  "api_key": "sk-ant-xxx",
  "base_url": "https://api.anthropic.com"
}
```

或使用 OpenAI 模型：

```json
{
  "model": "openai:gpt-4o",
  "api_key": "sk-xxx",
  "base_url": "https://api.openai.com/v1"
}
```

### 3. 启动服务

```bash
python server.py
```

服务地址：
- 主服务: http://localhost:8000
- API 文档: http://localhost:8000/docs

### 4. 测试请求

```bash
curl -X POST "http://localhost:8000/chat" \
  -H "Content-Type: application/json" \
  -d '{"query": "帮我分析一下2026-03-15的报警日志"}'
```

或使用 Python：

```python
import requests

resp = requests.post(
    "http://localhost:8000/chat",
    json={"query": "今天产线有什么故障？"},
)
print(resp.json()["answer"])
```

## API 接口

| 接口 | 方法 | 说明 |
|------|------|------|
| `/health` | GET | 健康检查 |
| `/chat` | POST | 发送消息，获取完整回复 |
| `/chat/stream` | POST | 流式对话（SSE） |

## 子Agent 说明

| 子Agent | 功能 | 技能 |
|---------|------|------|
| intent-classifier | 意图识别，判断是否为根因分析 | skills/intent-classifier/SKILL.md |
| root-cause-analysis | 执行日志根因分析 | skills/root-cause-analysis/SKILL.md |

## 工具说明

| 工具 | 功能 | 来源 |
|------|------|------|
| analyze_date | 对指定日期日志执行根因分析 | tools/alarm_tools.py |

## 依赖的现有脚本

所有依赖均已内聚到项目目录中：
- `skills/root-cause-analysis/scripts/extract_alarm_events.py` — PLC 报警事件提取与分析脚本
- `data/Log/` — 日志文件目录（UTF-8 编码）
- `data/alarm_analysis_report.txt` — 分析报告输出文件

## 技能系统（渐进式披露）

采用 deepagents 框架的 SkillsMiddleware 实现渐进式披露：

1. **启动时**: 仅加载每个技能的 `name` + `description`（约200 tokens）
2. **调用时**: 加载完整的 SKILL.md 内容（按需加载）

Token 消耗对比：
- 硬编码全文: ~4000+ tokens（每次加载全部技能）
- 渐进式披露: ~200 tokens（仅加载摘要，执行时按需加载）
