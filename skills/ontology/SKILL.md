---
name: ontology
description: >
  座椅产线本体层技能。基于 seat_line_topology.json 单一事实源生成 RDF 知识图谱
  (JSON-LD, 101 实体/669 三元组)，提供 SPARQL 语义查询、设备故障影响传播
  (下游链+产能损失估算)、字段语义字典 (81 字段 semantics/storage_class/unit/aggregation)。
  另有 PFMEA 工艺质量因果知识层 (pfmea: 命名空间, 1595 三元组) 及 v2.0 本体知识管理
  API (实体/规则/关系 CRUD + 文档导入/LLM 建模 + 快照重建，MySQL 持久化)。
  本体词汇命名空间 seat: http://shiyu.local/seat-line/。
allowed_tools:
  - run_in_terminal
  - create_file
  - read_file
  - grep_search
---

# 座椅产线本体层技能 (ontology)

## 技能概述

本技能在既有拓扑查询 (`/api/seat/*`) 与 InfluxDB 时序数据之上，提供**语义查询**能力：
SPARQL 图查询、设备故障影响传播、字段语义字典。所有 RDF 三元组均由
`seat_line_topology.json`（单一事实源）**生成**，严禁手工编辑 JSON-LD。

### 核心能力

| 能力 | 说明 | 对应脚本 |
|------|------|----------|
| 词汇定义 | 命名空间/类/对象属性（唯一语义来源） | `ontology_vocab.py` |
| 本体生成 | topology.json → rdflib.Graph → JSON-LD | `build_ontology.py` |
| 完整性校验 | SHACL-lite: 工艺链连通/key_fields 语义/ID 一致性 | `build_ontology.py --validate` |
| SPARQL 查询 | SELECT-only 图查询（护栏+limit） | `ontology_graph.py --sparql` |
| 影响传播 | 设备→工位→下游链+停机/产能损失估算 | `ontology_graph.py --impact EQ01` |
| 图统计 | 实体/三元组/类分布 | `ontology_graph.py --stats` |
| 字段语义 | 81 字段 semantics/storage_class/unit/aggregation | `ontology_graph.py` 内部 `field_semantics()` |

### 关键事实

- **命名空间**: `seat` = `http://shiyu.local/seat-line/`，`seatid` = `http://shiyu.local/seat-line/id/`
- **类**: Station(FS01-FS11) / Auxiliary(A01-A03) / Equipment(EQ01-EQ05) / Material(M01-M06) / Product(P01-P04) / Defect(ERR01-ERR03) / MeasurementProperty(字段语义)
- **processFlowTo 为 owl:TransitiveProperty** — 传递闭包下游即影响传播链
- **status / alarm_code 是 InfluxDB Tag 列**（非字段）— 影响传播直接读取记录列，不按 `_field` 过滤
- **lost_output_est 是估算值**（`est: true`），基于窗口内非 RUNNING 记录占比推算
- **产出字段特殊项**: FS03/FS09/FS10 为 `ok_count`+`ng_count` 合计；FS08 用 `sequence`（`attached_count` 是单周期件数，非累计）

## 目录结构

```
ontology/
├── SKILL.md                        # 本文件
├── seat_line_ontology.jsonld       # 生成的 RDF 图（JSON-LD，勿手工编辑）
├── data/
│   ├── pfmea_knowledge.json        # PFMEA 知识库（44 FM/59 原因/59 规则，重建产物）
│   └── pfmea_knowledge.jsonld      # PFMEA RDF 图（pfmea: 命名空间，1595 三元组）
├── prompts/
│   └── ontology_llm_modeling_prompt.md  # LLM 本体建模建议模板（只读建议，不直写库）
└── scripts/
    ├── ontology_vocab.py           # 词汇表：命名空间/类/属性（唯一语义来源）
    ├── build_ontology.py           # 生成器：topology.json → rdflib.Graph → JSON-LD
    ├── ontology_graph.py           # 查询层：SPARQL/影响传播/字段语义/图统计
    ├── parse_pfmea.py              # 抽取器：Excel → JSON 知识库 + JSON-LD（可复跑）
    └── pfmea_graph.py              # 溯源层：反向/正向/分层/Top-RPN
```

## 使用指南（渐进式披露）

按需逐步深入，先 CLI 快速验证，再按需查阅实现细节。

### 1. 快速验证（CLI）

```bash
# 生成本体 + SHACL-lite 校验（零错误才可通过）
/root/anaconda3/envs/shiyu/bin/python skills/ontology/scripts/build_ontology.py --validate

# 图统计
/root/anaconda3/envs/shiyu/bin/python skills/ontology/scripts/ontology_graph.py --stats

# SPARQL: EQ01 搭载的工位
/root/anaconda3/envs/shiyu/bin/python skills/ontology/scripts/ontology_graph.py \
  --sparql 'PREFIX seat: <http://shiyu.local/seat-line/> PREFIX seatid: <http://shiyu.local/seat-line/id/> SELECT ?st WHERE { seatid:EQ01 seat:installedAt ?st }'

# 影响传播: EQ01 故障
/root/anaconda3/envs/shiyu/bin/python skills/ontology/scripts/ontology_graph.py --impact EQ01 --lookback 1h
```

### 2. 修改拓扑后的再生成

`seat_line_topology.json` 变更（节点/边/字段语义）后必须重新生成：

```bash
/root/anaconda3/envs/shiyu/bin/python skills/ontology/scripts/build_ontology.py --validate
```

校验项: ① FS01→FS11 单连通链 ② key_fields 均有语义定义 ③ valid_*_ids 与节点清单一致。
校验失败退出码非 0。

### 3. API 集成

本体层路由已注册在 `routes/ontology_routes.py`（前缀 `/api/ontology`，5 个端点），
server.py 无热重载，改路由后须重启：

```bash
# 停止旧进程 → 重启
/root/anaconda3/envs/shiyu/bin/python server.py
```

端点列表（详见 `api_docs/ontology_api.md`）:

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/ontology/schema` | 本体模式（类/属性/字段语义） |
| GET | `/api/ontology/query?q=` | SPARQL 语义查询 |
| GET | `/api/ontology/fields` | 字段语义字典 |
| GET | `/api/ontology/impact/{device_id}` | 影响传播 + 产能损失估算 |
| GET | `/api/ontology/graph` | JSON-LD 图导出 |

### 4. seat_stats 集成说明

`seat_stats.py` 的累计产出字段已改为**本体优先**：`_resolve_output_priority()` 先查
`OntologyGraph.station_output_field()`，再回退硬编码 `_OUTPUT_FIELD_PRIORITY`；
FS03/FS09/FS10 的 `ok_count` 自动扩展为 `ok+ng` 合计。rdflib 不可用时静默降级。

## 设计原则

1. **单一事实源**: 只维护 `seat_line_topology.json`，RDF 由生成器产生，JSON-LD 不手工改
2. **分层**: `seat_topology.py`（高性能图遍历）保持原样，本体层在其上叠加，互不侵入
3. **安全护栏**: SPARQL 仅 SELECT，自动注入 LIMIT（上限 500）
4. **估算标注**: 影响传播的产能损失带 `est: true`，前端必须提示"估算"

## PFMEA 工艺质量因果知识层（独立命名空间）

在拓扑本体之外，另有一套**工艺质量因果知识层**（来源: K8 调角器产线 Process FMEA
`Rev_A_Updated_20170111.xls`，6 个子表），用于**根因分析（RCA）与因果溯源**：

| 产物 | 路径 | 说明 |
|------|------|------|
| 抽取脚本 | `scripts/parse_pfmea.py` | Excel → JSON 知识库 + JSON-LD 图谱（可复跑） |
| 知识库 | `data/pfmea_knowledge.json` | 44 失效模式 / 59 原因 / 59 因果规则 / 48 控制特性 |
| 知识图谱 | `data/pfmea_knowledge.jsonld` | 命名空间 `pfmea:`，1595 三元组 |
| 溯源工具 | `scripts/pfmea_graph.py` | 反向溯源 / 正向预测 / 分层过滤 / Top-RPN |
| 沉淀文档 | `pfmea_knowledge_guide.md` | 解析方法论 + 映射规则 + RCA 应用场景 |

核心因果链: `FailureCause --causes--> FailureMode --resultsIn--> FailureEffect`，
规则附 `S×O×D=RPN` 与特殊特性等级（CC/KCC/SC/KPC）。查询示例:

```bash
# 反向溯源: 现象 → 候选原因（按匹配度×S×O 排序）
/root/anaconda3/envs/shiyu/bin/python skills/ontology/scripts/pfmea_graph.py --backward "disc锁不住"
# 正向预测: 参数漂移 → 下游失效
/root/anaconda3/envs/shiyu/bin/python skills/ontology/scripts/pfmea_graph.py --forward "焊接参数"
# 全局最高风险 / 分层过滤 / JSON 输出
/root/anaconda3/envs/shiyu/bin/python skills/ontology/scripts/pfmea_graph.py --top 10
/root/anaconda3/envs/shiyu/bin/python skills/ontology/scripts/pfmea_graph.py --layer 参数层
/root/anaconda3/envs/shiyu/bin/python skills/ontology/scripts/pfmea_graph.py --backward "焊接" --json
```

> **单一事实源边界**: PFMEA 知识层使用独立命名空间 `pfmea:`，**不并入**
> `seat_line_ontology.jsonld`（后者仍由 `seat_line_topology.json` 生成、严禁手工编辑）。
> 两图通过 `mappedToStation / mappedToDefect` 谓词衔接（启发式映射，待工艺工程师复核）。

### v2.0 本体知识管理（MySQL 持久化 + API）

PFMEA 知识自 v2.0 起可**入库管理**：`ontology_control/` 数据层 + `routes/ontology_manage_routes.py`
（前缀 `/api/ontology`，35 个管理端点，含实体/规则/关系 CRUD、PFMEA 溯源、文档导入/LLM 建模、快照重建）。

| 能力 | 说明 | 位置 |
|------|------|------|
| 数据模型 | 5 张表（entities/rules/relationships/documents/import_jobs） | `ontology_control/ontology_models.py` |
| 仓储层 | CRUD + RPN 自动计算 + 引用清单 + 幂等 upsert | `ontology_control/ontology_repo.py` |
| 业务层 | 文档解析(.xls/.xlsx)/LLM 建模建议/confirm 入库/快照重建/种子 | `ontology_control/ontology_service.py` |
| 路由层 | 35 个 `/api/ontology/*` 端点 | `routes/ontology_manage_routes.py` |
| LLM 模板 | 建模建议输出结构（entityMappings/relationshipSuggestions/classificationFixes） | `prompts/ontology_llm_modeling_prompt.md` |

**关键约束**（与 seat 层一致的设计原则）：
1. **LLM 永不直接写库** — `llm-model` 异步产出 `ai_modeling` 建议，入库必须经人工 `confirm`；
2. **DB 为主存储，JSON 快照为从产物** — 每次 confirm 自动重建 `pfmea_knowledge.json(.jsonld)`，`POST /rebuild` 可手动重建；
3. **幂等** — 建表 `IF NOT EXISTS`、实体/关系 upsert 按唯一键去重、`POST /seed` 可重复执行；
4. **启动钩子** — server 启动时 `init_ontology_tables()` + 存量种子导入（DB 未就绪仅 warning，不阻断）。

管理 API 常见调用：

```bash
# 实体/规则列表（默认 RPN 降序）
curl "http://localhost:8000/api/ontology/entities?page_size=5"
curl "http://localhost:8000/api/ontology/rules?sort_by=rpn&order=desc&page_size=5"
# PFMEA 溯源（读快照，DB 不可用也可用）
curl "http://localhost:8000/api/ontology/pfmea/backward?keyword=ERR01"
curl "http://localhost:8000/api/ontology/pfmea/stats"
# 文档导入全链路
curl -X POST http://localhost:8000/api/ontology/import/documents \
  -F "file=@skills/ontology/Rev_A_Updated_20170111.xls"
# 图谱按命名空间导出（seat / pfmea / all）
curl "http://localhost:8000/api/ontology/graph?namespace=all"
```

> 完整端点与字段见 `api_docs/ontology_api.md`（v2.0）与 `api_docs/ontology_api_frontend.md`；
> 新增端点注册在 server.py（`ontology_manage_router`），改路由后须重启服务。

## 已知风险与降级

| 风险 | 降级方案 |
|------|----------|
| rdflib 安装失败 | seat_stats 已 try/except 降级为硬编码映射；本体 API 不可用 |
| 停机估算不精确 | 记录占比 × 窗口分钟近似，前端标注 est |
| SPARQL 性能 | 内存图仅 669 三元组，查询毫秒级；limit 护栏兜底 |
