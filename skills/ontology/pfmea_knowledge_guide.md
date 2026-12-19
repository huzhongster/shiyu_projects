# K8 调角器产线 PFMEA 因果知识沉淀（根因分析与因果溯源用）

> **文档定位**：从 `Rev_A_Updated_20170111.xls`（K8 调角器产线 **Process FMEA + Control Plan**，
> 6 个子表）中抽取**本体实体关联规则与因果变量关系**，形成可支撑**根因分析（RCA）**与
> **因果溯源**业务的知识应用。本文档是"知识应用沉淀"的**文本形态**，配套产物：
>
> | 产物 | 路径 | 说明 |
> |------|------|------|
> | 知识库（结构化） | `data/pfmea_knowledge.json` | 实体 + 因果规则 + 变体覆盖 |
> | 知识图谱（RDF） | `data/pfmea_knowledge.jsonld` | 1595 三元组，SPARQL 可查 |
> | 抽取脚本 | `scripts/parse_pfmea.py` | Excel → 知识库/图谱（可复用） |
> | 溯源工具 | `scripts/pfmea_graph.py` | 反向溯源 / 正向预测 / 分层过滤 |

---

## 1. 源数据结构解析

### 1.1 子表构成（6 个变体）

| # | 工作表名 | 变体码 | 客户件号 |
|---|----------|--------|----------|
| 0 | `K8 3RD IB LH&RH` | `3rd_IB_LH_RH`（三代 IB 内板） | FC00AAS93942 / FC00AAS93925 |
| 1 | `K8 3RD OB LH&RH` | `3rd_OB_LH_RH`（三代 OB 外板） | FC00AAS93944 / FC00AAS93923 |
| 2 | `K8 2nd 60OB 7PASS&5pass` | `2nd_60OB_7P_5P`（二代 60OB） | FC00AAS95309 / FC00AAS94044 |
| 3 | `K8 2nd 60IB` | `2nd_60IB` | FC00AAS95303 |
| 4 | `K8 2nd 40IB` | `2nd_40IB` | FC00AAS95220 |
| 5 | `K8 2ND 40 OB -7Pass&5PASS` | `2nd_40OB_7P_5P`（二代 40OB） | FC00AAS95224 / FC00AAS94075 |

> **关键发现**：44 个失效模式中 **44 个（100%）被全部 6 个变体共享**——同一套
> 工艺失效知识适用于整个 K8 产品族，知识库无需按变体重复维护，仅需标记适用性。

### 1.2 工作表内部结构（FMEA 区 C00-C14 + Control Plan 区 C19-C31）

| 列 | FMEA 区 | 列 | Control Plan 区 |
|----|---------|----|-----------------|
| C00 | 过程步骤 Process Step（10R~60R / OP010 / OP100/110 / OP120 / OP130） | C19 | 零件/过程号 |
| C01 | 过程功能/要求 | C20 | 过程名称 |
| C02 | **潜在失效模式** | C21 | 机器/装置/夹具/工具 |
| C03 | **潜在失效后果** | C22/C23 | 特性（产品/过程） |
| C04 | **SEV 严重度 (1-10)** | C25 | 特殊特性等级（CC/KCC/SC/KPC） |
| C05 | 级别 CLASS | C26 | 产品/过程规格公差 |
| C06 | **潜在失效起因/机理** | C27 | 评价/测量技术 |
| C07 | **OCCUR 频度 (1-10)** | C28/C29 | 样件尺寸/频次 |
| C08 | 当前预防控制 | C30 | 控制方法 |
| C09 | 当前探测控制 | C31 | 反应计划&纠正措施 |
| C10 | **DETECT 探测度 (1-10)** | | |
| C11 | **RPN = S×O×D** | | |
| C12 | 建议措施 | | |

### 1.3 工艺链（10 个过程步骤）

```
10R 来料接收 → 20R 来料检测 → 30R 散件存储 → 40R 生产准备
  → OP010 刻印二维码 → OP100/110 激光焊接 → OP120 MAG焊接/功能件焊接
  → OP130 功能测试 → 50R 围堵 → 60R 包装/入库/发运
```

---

## 2. 实体抽取规则（Excel 列 → 本体实例）

| 本体类（命名空间 `pfmea:`） | 来源 | 数量 | 说明 |
|------------------------------|------|------|------|
| `ProcessStep` 过程步骤 | C00 | 10 | `STP-10R` … `STP-OP100110` |
| `FailureMode` 失效模式 | C02 | 44 | 唯一键=(步骤, 失效模式语义归一化文本) |
| `FailureCause` 失效原因 | C06 | 59 | 单元格内多原因按编号/换行拆分 |
| `FailureEffect` 失效后果 | C03 | 44 | 聚合同失效模式后果 |
| `ControlCharacteristic` 控制特性 | C19~C31 | 48 | 规格/测量/频次/反应计划 |
| `ProductVariant` 产品变体 | 工作表名 | 6 | 变体码 + 客户件号 |

### 2.1 失效模式合并规则（跨子表去重）

6 个子表同一步骤的失效模式**文本近似但书写不一**（如
`后靠角度超差 Back angle out of spec` vs `后靠角度超差Back angle out of spec`）。
合并采用**语义归一化键**：折叠中英文间空白 + 小写 + 折叠空白，
以**首次出现文本**作为展示名，从而 45 → 44 去重成功。

### 2.2 原因拆分规则

同单元格多原因（`1.焊接参数不正确 2.保护镜污染 3.除尘系统不工作`）按
`编号前缀 / 换行 / 中英文分句` 拆分，得到 59 条独立原因实体。

### 2.3 根因四层分类（对齐 root-cause-analysis 技能的 4 层模型）

| 层 | 关键词启发式 | 数量 | 典型原因 |
|----|-------------|------|----------|
| 硬件层 | 磨损/损坏/故障/污染/不工作/脏… | 10 | 仿形块磨损、保护镜污染、机器人或激光器故障 |
| 参数层 | 参数/程序/电流/电压/设置/压力… | 15 | 焊接参数不正确、程序设置错误 |
| 工况层 | 油脂/油污/间隙/超差/热量/来料… | 9 | 零件表面有油脂、零件超差、夹具上有焊渣 |
| 运维层 | 忘记/漏装/错误/未及时/操作/培训… | 25 | 作业员忘记操作、员工漏装、操作失误 |

> 运维层占比 42% —— 人员作业类原因最需防错（POKA-YOKE）与作业指导书管控。

---

## 3. 关系/因果规则抽取

### 3.1 因果链核心模型

每条 FMEA 行天然构成一条**三段因果链**，本知识库抽取为一条因果规则：

```mermaid
flowchart LR
    C["FailureCause 原因<br/>(59个: 硬件/参数/工况/运维)"] -->|"pfmea:causes<br/>S×O 先验概率"| FM["FailureMode 失效模式<br/>(44个)"]
    FM -->|"pfmea:occursAt"| ST["ProcessStep 过程步骤<br/>(10个)"]
    FM -->|"pfmea:resultsIn"| E["FailureEffect 失效后果<br/>(顾客不满意/强度不足/影响功能…)"]
    FM -.->|"pfmea:preventedBy/detectedBy"| CT["Control 控制措施"]
    ST -->|"pfmea:controlledBy"| CP["ControlCharacteristic 控制特性<br/>(48个: 规格/测量/频次/反应计划)"]
    FM -.->|"pfmea:appliesTo"| V["ProductVariant 变体<br/>(6个)"]
```

### 3.2 规则结构（59 条因果规则）

```json
{
  "id": "RULE-OP100110-17-01",
  "step": "OP100/110", "stepId": "STP-OP100110",
  "causeId": "CAU-OP100110-17-01", "cause": "焊接参数不正确 welding parameter not correct",
  "failureModeId": "FM-OP100110-17", "failureMode": "A板和disc焊缝熔深太浅",
  "effectId": "EFF-OP100110-17", "effect": "不能满足强度要求 not meet welding strength requirement",
  "sev": 8, "occ": 3, "detect": 3, "rpn": 72,
  "class": null,
  "variants": ["3rd_IB_LH_RH", "3rd_OB_LH_RH", "2nd_60OB_7P_5P", "2nd_60IB", "2nd_40IB", "2nd_40OB_7P_5P"]
}
```

### 3.3 规则价值公式（根因排序用）

- **反向溯源排序分**：`匹配度 × S × O`（S×O 为失效发生先验概率的代理指标）
- **RPN** = S×O×D（改进优先级：先降 S（设计/工艺），再降 O（预防），后降 D（探测））
- **特殊特性**：CC（关键特性）/ KCC / SC / KPC —— 特性等级越高，根因排查优先级越高

---

## 4. 与现有座椅产线本体（`seat:`）的衔接

现有 `seat_line_ontology.jsonld`（101 实体/669 三元组）描述**物理拓扑**（工位 FS01-11、
设备 EQ01-05、物料 M01-06、产品 P01-04、不良 ERR01-03、测量字段 field.*）。
PFMEA 知识层在其上补充**工艺质量因果知识**，通过映射谓词衔接：

| PFMEA 实体 | 映射谓词 | 目标实体（seatid:） | 建议 |
|-----------|---------|--------------------|------|
| ProcessStep OP010（刻印二维码） | `mappedToStation` | `FS11` 激光打码&成品下线 | 需人工确认 |
| ProcessStep OP100/110/OP120（焊接） | `mappedToStation` | `FS07` 总成补焊机器人工作站 / `FS06` 调角器压装+骨架合拼 | 需人工确认 |
| ProcessStep OP130（功能测试） | `mappedToStation` | `FS08` 功能附件装配工位 | 需人工确认 |
| ProcessStep 50R（围堵） | `mappedToStation` | `A02` 返修隔离区 | 需人工确认 |
| FailureMode（焊接类失效） | `mappedToDefect` | `ERR01` 焊接不良件 | 启发式，需人工复核 |
| FailureMode（尺寸/角度类） | `mappedToDefect` | `ERR02` 尺寸超差件 | 启发式，需人工复核 |
| FailureMode（装配/功能类） | `mappedToDefect` | `ERR03` 装配缺陷件 | 启发式，需人工复核 |
| ControlCharacteristic 熔深/扭矩等 | `mappedField`（建议新增） | `field.*` 测量字段 | 建议后续人工映射 |

> ⚠️ **单一事实源原则**：PFMEA 知识层使用独立命名空间 `pfmea:`，**不并入**
> `seat_line_ontology.jsonld`（该文件由 `seat_line_topology.json` 生成，严禁手工编辑）。
> 两图按需联合查询：`seat:` 提供"故障在哪、影响谁"，`pfmea:` 提供"为什么会坏、如何防"。

---

## 5. 知识图谱（JSON-LD）说明

- 命名空间：`pfmea:` = `http://shiyu.local/pfmea/`，实例 `pfmeaid:` = `http://shiyu.local/pfmea/id/`
- **1595 三元组**：44 FailureMode + 59 FailureCause + 44 FailureEffect + 48
  ControlCharacteristic + 10 ProcessStep + 6 ProductVariant + 类/属性声明
- 对象属性：`causes`（原因→失效）、`resultsIn`（失效→后果）、`occursAt`（失效→步骤）、
  `controlledBy`（步骤→控制特性）、`preventedBy/detectedBy`（控制措施）、`appliesTo`（变体）
- 数据属性：`hasSeverity / hasOccurrence / hasDetection / hasRPN / specialClass /
  causeLayer / hasSpecification / hasMeasurementMethod / sampleSize / hasReactionPlan …`

SPARQL 示例（OP130 功能测试失效模式按 RPN 排序）：

```sparql
PREFIX pf:  <http://shiyu.local/pfmea/>
PREFIX pfid:<http://shiyu.local/pfmea/id/>
SELECT ?fm ?name ?sev ?rpn WHERE {
  ?fm pf:occursAt pfid:STP-OP130 .
  ?fm pf:hasName ?name . ?fm pf:hasSeverity ?sev . ?fm pf:hasRPN ?rpn
} ORDER BY DESC(?rpn)
```

---

## 6. 根因分析与因果溯源业务应用

### 6.1 反向溯源（现象 → 原因，RCA 主场景）

**场景**：OP130 功能测试发现 `disc锁不住` → 追溯候选原因：

```bash
python scripts/pfmea_graph.py --backward "disc锁不住"
```
```
RPN=72 S=8 | B板和disc焊缝熔深太深 → disc锁不住 → 顾客不满意 @ OP130
RPN=72 S=8 | disc间隙问题           → disc锁不住 → 顾客不满意 @ OP130
```
→ 进一步沿 `OP100/110` 熔深太深的原因链正向展开（见 6.2），即可定位
焊接参数/保护镜/除尘系统等**硬件参数层**根因，与 PLC 报警、InfluxDB 参数漂移
数据交叉验证，实现"现象→工艺原因→设备变量"全链路溯源。

### 6.2 正向预测（原因/变量 → 后果）

**场景**：InfluxDB 监测到焊接电流/电压参数漂移 → 预测下游失效：

```bash
python scripts/pfmea_graph.py --forward "焊接参数" --limit 6
```
```
RPN=81 S=9 | 焊接参数不正确 → A板和disc焊缝熔深太深 → disc卡死 @ OP100/110
RPN=80 S=8 | 焊接参数不正确 → 焊缝有气孔            → 强度不足    @ OP120
RPN=72 S=8 | 焊接参数不正确 → A板和disc焊缝熔深太浅 → 强度不足    @ OP100/110
...
```
→ 可对接 `ontology --impact` 将失效后果换算为下游产能损失。

### 6.3 其他查询

```bash
python scripts/pfmea_graph.py --step OP100/110      # 步骤失效模式清单（按 RPN）
python scripts/pfmea_graph.py --top 10              # 全局最高风险规则
python scripts/pfmea_graph.py --layer 参数层         # 按根因分层过滤
python scripts/pfmea_graph.py --variants 2nd_40IB   # 按变体过滤
python scripts/pfmea_graph.py --backward "焊接" --json   # JSON 供 SubAgent 消费
```

### 6.4 与既有技能协同

| 现有技能 | 协同方式 |
|---------|---------|
| `root-cause-analysis`（D1-D7） | D3 四层根因模型 ↔ 本知识库 `causeLayer` 分类直接对齐；D6 可信度量化可引入 S×O×D 作为先验权重 |
| `seat-rca`（时序溯源） | 时序检测到的异常字段/变量 ↔ 本知识库 `--forward` 预测其导致的失效模式 |
| `ontology`（拓扑影响传播） | 失效后果 ↔ `--impact` 产能损失估算，因果链末端对接工艺流 |
| `capacity-analysis` / `quality` | RPN 高失效模式 ↔ 停机/不良损失，指导改进优先级 |

---

## 7. 数据洞察（2026-08 解析快照）

| 维度 | 数值 | 洞察 |
|------|------|------|
| 失效模式总数 | 44（6 变体全覆盖） | K8 产品族工艺知识统一 |
| 因果规则 | 59（59 原因 + 44 后果） | 原因→失效多为 1:N，部分 1:1 |
| 最高 RPN | **112**（`压衬套时 disc轴底部悬空 → disc轴脱落` @ OP100/110） | 夹具工装类问题最需防错 |
| 高 SEV 步骤 | OP100/110 激光焊接（SEV 均值 7.7） | 焊接质量直接决定安全性（调角器断裂风险） |
| 后果聚类 | 顾客不满意(10)、强度不足(6)、影响功能(4) | 客户体验与安全类后果为主 |
| 原因分层 | 运维 25 / 参数 15 / 硬件 10 / 工况 9 | 人员作业 + 参数漂移为两大主因 |
| 特殊特性 | CC/KCC/SC/KPC 各 2 条 | 8 条高优先级规则需重点管控 |

---

## 8. 局限与后续建议

1. **映射待人工确认**：`mappedToStation / mappedToDefect / mappedField` 为启发式，
   建议工艺/质量工程师复核后固化。
2. **多原因组合**：FMEA 原因间多为"或"关系，未建模"与"组合失效；RPN 为乘法模型，
   对低概率高后果场景可能低估（建议同时参考 SEV 独立排序）。
3. **时效性**：源文件 Rev A 为 2017-01-11 版本，措施执行结果（C14）大多为空，
   建议定期以最新 FMEA 版本重跑 `parse_pfmea.py` 更新知识库。
4. **扩展方向**：将知识库与 PLC 报警码、InfluxDB 字段做词表对齐（如 `weld_current_a`
   ↔ "焊接参数"），即可实现报警→原因→失效→后果的自动化因果链推理。

---

## 9. 管理与维护（v2.0 新增）

> v2.0 起，PFMEA 知识库从"脚本产物"升级为**可管理知识资产**：MySQL 持久化 + 管理 API +
> 文档导入流水线。本节说明存储结构、导入确认流程与运维操作。

### 9.1 MySQL 持久化（5 张表）

| 表 | 说明 | 关键列 |
|----|------|--------|
| `ontology_entities` | 实体（step/variant/failure_mode/cause/effect/device/defect/parameter 8 类） | entity_id UNIQUE, properties/meta JSON, status(pending/confirmed), source |
| `ontology_rules` | 因果规则（59 条来源） | rule_id UNIQUE, cause/failure_mode/effect + S×O×D + rpn(自动), class, variants JSON |
| `ontology_relationships` | 关系边（9 种 predicate） | rel_id UNIQUE, **uk_src_tgt_pred (source_id,target_id,predicate)** |
| `ontology_documents` | 导入文档（含 draft/ai_modeling JSON） | doc_id UNIQUE, status(uploaded/drafted/ai_drafted/confirmed/failed) |
| `ontology_import_jobs` | 导入任务（parse/llm_model/confirm） | job_id UNIQUE, status(running/success/failed), detail JSON |

建表由 `ontology_control/ontology_models.py::init_ontology_tables()` 幂等执行
（`CREATE TABLE IF NOT EXISTS`），server 启动时自动调用；数据库未就绪仅 warning 不阻断。
JSON 列经 pymysql 读写时自动序列化/反序列化（`ontology_repo.py` 的 `_clean`/`_hydrate`）。

### 9.2 文档导入与确认流程

```
上传(uploaded) → 解析(drafted) → LLM 建模建议(ai_drafted) → 人工预览 → 确认(confirmed → 入库+重建快照)
```

1. `POST /api/ontology/import/documents` 上传 `.xls/.xlsx`（其余格式 400）；
2. `POST /api/ontology/import/documents/{doc_id}/parse` 本地解析为 draft（10 步骤/6 变体/44 FM/59 原因/59 规则）；
3. `POST .../llm-model` **异步**触发 LLM 本体建模建议（entityMappings / relationshipSuggestions /
   classificationFixes，每条含 reason），前端轮询文档状态至 `ai_drafted`；
4. `GET .../model-preview` 人工预览 AI 建议；
5. `POST .../confirm` 批量 upsert 实体/规则/关系 → 文档置 confirmed → **自动重建**
   `data/pfmea_knowledge.json` 与 `.jsonld` 快照。

> **原则**：LLM 建议只写 `ai_modeling` 字段，**永不直接写库**；入库必须经人工确认。

### 9.3 快照与种子

| 操作 | 命令 | 说明 |
|------|------|------|
| 重建快照 | `POST /api/ontology/rebuild` | 优先用最新 confirmed 文档 draft 重建；无文档时从 DB 五表拼装 |
| 存量种子 | `POST /api/ontology/seed` | 从 `data/pfmea_knowledge.json` 幂等导入（实体/关系按唯一键去重） |
| CLI 复跑 | `python scripts/parse_pfmea.py <xls> -o data/pfmea_knowledge.json` | 脚本级重建（不经 DB） |

启动时自动执行"建表 + 存量种子"，日志可见 `ontology seed: N entities, M rules, K relationships`；
若为 warning（DB 未就绪/种子失败），可在 DB 恢复后手工 `POST /api/ontology/seed` 重试。

### 9.4 管理 API 与只读 API 的关系

- **只读面（v1.0）**: `/schema`（新增 `pfmea` 词汇）、`/graph?namespace=seat|pfmea|all`、`/query`、`/fields`、`/impact`；
- **管理面（v2.0）**: `/entities`、`/rules`、`/relationships` CRUD；`/pfmea/*` 溯源；`/import/*` 导入；`/rebuild`、`/seed`；
- **溯源只读端点直接读快照 JSON**（`data/pfmea_knowledge.json`），即使 MySQL 暂不可用仍可服务查询；
  写入与统计更新依赖 MySQL。

> 完整端点定义见 `api_docs/ontology_api.md`（v2.0），前端集成见 `api_docs/ontology_api_frontend.md`。
