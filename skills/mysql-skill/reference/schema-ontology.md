<!-- 生成物：由 gen_references.py 生成，勿手工编辑；修改 schema JSON 后重新生成 -->
# MySQL `ontology` 域表结构

- **引擎**: mysql　**表数**: 5
- **说明**: 本体知识库：实体/规则/关系/文档/导入任务

## 表清单

| 表 | 说明 | 列数 | 索引 | 管理 |
|---|---|---|---|---|
| [`ontology_entities`](#ontology_entities) | 本体实体表（过程步骤/产品变体/失效模式/失效原因/失效后果/设备/缺陷/参数） | 13 | 4 | ✅ |
| [`ontology_rules`](#ontology_rules) | PFMEA 因果规则表（cause→failureMode→effect，S/O/D/RPN） | 20 | 5 | ✅ |
| [`ontology_relationships`](#ontology_relationships) | 本体实体关系表（源实体-谓词-目标实体） | 10 | 6 | ✅ |
| [`ontology_documents`](#ontology_documents) | 本体导入原始文档表（.xls/.xlsx 及解析/建模结果） | 11 | 2 | ✅ |
| [`ontology_import_jobs`](#ontology_import_jobs) | 本体导入流水线任务表（parse/llm_model/confirm） | 8 | 3 | ✅ |

## ontology_entities

> 本体实体表（过程步骤/产品变体/失效模式/失效原因/失效后果/设备/缺陷/参数）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 自增ID |
| `entity_id` | VARCHAR(64) | ✗ | 🟡UNI | - | - | 业务实体ID（如 STP-OP010 / FM-OP130-01 / CAU-OP130-01-02） |
| `entity_type` | VARCHAR(32) | ✗ |  | - | - | 实体类型：step/variant/failure_mode/cause/effect/device/defect/parameter |
| `name` | VARCHAR(512) | ✗ |  | - | - | 实体名称（中文展示名） |
| `name_en` | VARCHAR(512) | ✓ |  | NULL | - | 英文名 |
| `description` | TEXT | ✓ |  | NULL | - | 描述 |
| `properties` | JSON | ✓ |  | NULL | - | 扩展属性（sev/occ/detect/rpn/function/variants/effect 等） |
| `meta` | JSON | ✓ |  | NULL | - | 语义元数据（causeLayer/mappedStation/mappedDefect/specialClass 等） |
| `source` | VARCHAR(16) | ✗ |  | 'manual' | - | 来源：pfmea=解析产物 manual=人工录入 import=导入确认 |
| `status` | VARCHAR(16) | ✗ |  | 'pending' | - | 状态：pending=待确认 confirmed=已确认 |
| `doc_id` | BIGINT | ✓ |  | NULL | - | 来源导入文档ID（ontology_documents.id） |
| `created_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | - | 创建时间 |
| `updated_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | 更新时间 |

- 索引 `uk_entity_id`: UNIQUE (entity_id)
- 索引 `idx_type_status`: (entity_type, status)
- 索引 `idx_source`: (source)
- 索引 `idx_doc`: (doc_id)

## ontology_rules

> PFMEA 因果规则表（cause→failureMode→effect，S/O/D/RPN）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 自增ID |
| `rule_id` | VARCHAR(64) | ✗ | 🟡UNI | - | - | 规则ID（如 RULE-OP130-01-02） |
| `step` | VARCHAR(32) | ✓ |  | NULL | - | 过程步骤码（如 OP130） |
| `step_id` | VARCHAR(64) | ✓ |  | NULL | - | 步骤实体ID（STP-OP130） |
| `cause_id` | VARCHAR(64) | ✓ |  | NULL | - | 原因实体ID（CAU-...） |
| `cause` | VARCHAR(512) | ✓ |  | NULL | - | 失效原因文本 |
| `failure_mode_id` | VARCHAR(64) | ✓ |  | NULL | - | 失效模式实体ID（FM-...） |
| `failure_mode` | VARCHAR(512) | ✓ |  | NULL | - | 失效模式文本 |
| `effect_id` | VARCHAR(64) | ✓ |  | NULL | - | 失效后果实体ID（EFF-...） |
| `effect` | VARCHAR(512) | ✓ |  | NULL | - | 失效后果文本 |
| `sev` | INT | ✓ |  | NULL | - | 严重度 S（1-10） |
| `occ` | INT | ✓ |  | NULL | - | 频度 O（1-10） |
| `detect` | INT | ✓ |  | NULL | - | 探测度 D（1-10） |
| `rpn` | INT | ✓ |  | NULL | - | 风险优先数 RPN = S×O×D（自动计算） |
| `class` | VARCHAR(32) | ✓ |  | NULL | - | 特殊特性等级（CC/KCC/SC/KPC） |
| `variants` | JSON | ✓ |  | NULL | - | 适用变体列表（如 ["2nd_40IB"]） |
| `status` | VARCHAR(16) | ✗ |  | 'pending' | - | 状态：pending/confirmed |
| `doc_id` | BIGINT | ✓ |  | NULL | - | 来源导入文档ID |
| `created_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | - | 创建时间 |
| `updated_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | 更新时间 |

- 索引 `uk_rule_id`: UNIQUE (rule_id)
- 索引 `idx_step`: (step)
- 索引 `idx_status`: (status)
- 索引 `idx_rpn`: (rpn)
- 索引 `idx_doc`: (doc_id)

## ontology_relationships

> 本体实体关系表（源实体-谓词-目标实体）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 自增ID |
| `rel_id` | VARCHAR(64) | ✗ | 🟡UNI | - | - | 关系ID（如 REL-STP-OP130-01） |
| `source_id` | VARCHAR(64) | ✗ |  | - | - | 源实体ID |
| `target_id` | VARCHAR(64) | ✗ |  | - | - | 目标实体ID |
| `predicate` | VARCHAR(32) | ✗ |  | - | - | 关系谓词（causes/resultsIn/occursAt/controlledBy/preventedBy/detectedBy/appliesTo/mappedToStation/mappedToDefect） |
| `properties` | JSON | ✓ |  | NULL | - | 扩展属性 |
| `status` | VARCHAR(16) | ✗ |  | 'pending' | - | 状态：pending/confirmed |
| `doc_id` | BIGINT | ✓ |  | NULL | - | 来源导入文档ID |
| `created_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | - | 创建时间 |
| `updated_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | 更新时间 |

- 索引 `uk_rel_id`: UNIQUE (rel_id)
- 索引 `uk_src_tgt_pred`: UNIQUE (source_id, target_id, predicate)
- 索引 `idx_source`: (source_id)
- 索引 `idx_target`: (target_id)
- 索引 `idx_predicate`: (predicate)
- 索引 `idx_doc`: (doc_id)

## ontology_documents

> 本体导入原始文档表（.xls/.xlsx 及解析/建模结果）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 自增ID |
| `doc_id` | VARCHAR(64) | ✗ | 🟡UNI | - | - | 文档ID（uuid） |
| `file_name` | VARCHAR(255) | ✗ |  | - | - | 原始文件名 |
| `file_path` | VARCHAR(512) | ✓ |  | NULL | - | 存储路径（相对项目根） |
| `file_type` | VARCHAR(16) | ✓ |  | NULL | - | 文件类型：xls/xlsx/其他 |
| `status` | VARCHAR(16) | ✗ |  | 'uploaded' | - | 状态流转：uploaded→drafted→ai_drafted→confirmed / failed |
| `draft` | JSON | ✓ |  | NULL | - | 本地解析出的结构化知识库（kb） |
| `ai_modeling` | JSON | ✓ |  | NULL | - | LLM 建模建议（实体映射/关系补全/分类修正） |
| `error` | VARCHAR(1000) | ✓ |  | NULL | - | 失败原因 |
| `created_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | - | 创建时间 |
| `updated_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | on update CURRENT_TIMESTAMP | 更新时间 |

- 索引 `uk_doc_id`: UNIQUE (doc_id)
- 索引 `idx_status`: (status)

## ontology_import_jobs

> 本体导入流水线任务表（parse/llm_model/confirm）

| 列 | 类型 | 空 | 键 | 默认 | 额外 | 说明 |
|---|---|---|---|---|---|---|
| `id` | BIGINT | ✓ | 🔴PRI | - |  auto_increment | 自增ID |
| `job_id` | VARCHAR(64) | ✗ | 🟡UNI | - | - | 任务ID（uuid） |
| `doc_id` | VARCHAR(64) | ✓ |  | NULL | - | 关联文档ID |
| `job_type` | VARCHAR(16) | ✗ |  | - | - | 任务类型：parse/llm_model/confirm |
| `status` | VARCHAR(16) | ✗ |  | 'running' | - | 状态：running/success/failed |
| `detail` | JSON | ✓ |  | NULL | - | 结果摘要（条数/耗时等） |
| `created_at` | TIMESTAMP | ✗ |  | CURRENT_TIMESTAMP | - | 创建时间 |
| `finished_at` | DATETIME | ✓ |  | NULL | - | 完成时间 |

- 索引 `uk_job_id`: UNIQUE (job_id)
- 索引 `idx_doc`: (doc_id)
- 索引 `idx_status`: (status)
