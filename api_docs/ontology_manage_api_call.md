# 本体知识管理 API 调用文档（v2.0 面向前端）

> **版本**: v2.0
> **更新日期**: 2026-08-10
> **Base URL**: `http://<host>:8000`
> **API Prefix**: `/api/ontology`
> **Content-Type**: 除上传外均为 `application/json; charset=utf-8`
> **面向对象**: 前端工程师 / 大屏开发 / 智能体集成
> **配套文档**: `ontology_api.md`（只读接口全量版）、`ontology_api_frontend.md`（前端集成指南）
> **本文档覆盖**: 实体/规则/关系 CRUD、PFMEA 溯源查询、文档导入 + LLM 建模、快照重建/种子导入、图谱/词汇表导出。所有样例均为**线上实测返回**。

---

## 目录

1. [通用说明](#1-通用说明)
2. [接口总览](#2-接口总览)
3. [A 实体管理 /entities](#a-实体管理-entities)
4. [B 规则管理 /rules](#b-规则管理-rules)
5. [C 关系管理 /relationships](#c-关系管理-relationships)
6. [D PFMEA 溯源查询 /pfmea/*](#d-pfmea-溯源查询-pfmea)
7. [E 文档导入 + LLM 建模 /import/*](#e-文档导入--llm-建模-import)
8. [F 快照重建 / 存量种子 /rebuild /seed](#f-快照重建--存量种子-rebuild-seed)
9. [G 图谱与词汇表导出（v2.0 增强）](#g-图谱与词汇表导出v20-增强)
10. [典型调用流程](#10-典型调用流程)
11. [错误码表与前端处理建议](#11-错误码表与前端处理建议)

---

## 1. 通用说明

### 1.1 请求约定

- 所有写操作（POST/PUT/DELETE）需 `Content-Type: application/json`，UTF-8 编码（中文直接传）。
- 上传接口使用 `multipart/form-data`，文件字段名固定为 `file`。
- 若启用鉴权，需携带 `Authorization: Bearer <token>`；本体路由未强制鉴权，由网关统一控制。

### 1.2 分页约定（所有列表接口统一）

```json
{ "total": 59, "page": 1, "page_size": 20, "items": [ ... ] }
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `total` | int | 总条数 |
| `page` | int | 当前页码（≥1） |
| `page_size` | int | 每页条数（实体/规则 1-200 默认 20；关系 1-500 默认 50） |
| `items` | array | 当前页数据 |

### 1.3 常量取值

| 常量 | 取值 |
|------|------|
| `entity_type` | `step` / `variant` / `failure_mode` / `cause` / `effect` / `device` / `defect` / `parameter` |
| `entity_status` | `pending` / `confirmed` |
| `rule_status` | `pending` / `confirmed` |
| `rel_status` | `pending` / `confirmed` |
| `predicate` | `causes` / `resultsIn` / `occursAt` / `controlledBy` / `preventedBy` / `detectedBy` / `appliesTo` / `mappedToStation` / `mappedToDefect` |
| `doc_status` | `uploaded` / `drafted` / `ai_drafted` / `confirmed` / `failed` |
| `job_type` | `parse` / `llm_model` / `confirm` |
| `job_status` | `running` / `success` / `failed` |
| `causeLayer` | `hardware`（硬件层）/ `parameter`（参数层）/ `condition`（工况层）/ `operation`（运维层） |
| `defectCode` | `ERR01`（焊接）/ `ERR02`（尺寸）/ `ERR03`（装配） |

### 1.4 溯源端点通用筛选

所有 `/pfmea/*` 查询端点均支持 `variants` 参数（逗号分隔多值，用于按产品变体过滤），例如：`&variants=2nd_40IB,3rd_IB_LH_RH`。

---

## 2. 接口总览

| 分组 | 方法 | 路径 | 用途 |
|------|------|------|------|
| A 实体 | GET | `/entities` | 分页查询实体 |
| A 实体 | GET | `/entities/{entity_id}` | 实体详情 |
| A 实体 | POST | `/entities` | 新建实体 |
| A 实体 | PUT | `/entities/{entity_id}` | 更新实体 |
| A 实体 | DELETE | `/entities/{entity_id}` | 删除实体（返回引用清单） |
| B 规则 | GET | `/rules` | 分页查询规则（默认 RPN 降序） |
| B 规则 | GET | `/rules/{rule_id}` | 规则详情 |
| B 规则 | POST | `/rules` | 新建规则（RPN 自动计算） |
| B 规则 | PUT | `/rules/{rule_id}` | 更新规则（S/O/D 变化自动重算 RPN） |
| B 规则 | DELETE | `/rules/{rule_id}` | 删除规则 |
| C 关系 | GET | `/relationships` | 分页查询关系 |
| C 关系 | GET | `/relationships/{rel_id}` | 关系详情 |
| C 关系 | POST | `/relationships` | 新建关系（predicate 白名单） |
| C 关系 | PUT | `/relationships/{rel_id}` | 更新关系 |
| C 关系 | DELETE | `/relationships/{rel_id}` | 删除关系 |
| D 溯源 | GET | `/pfmea/backward` | 反向溯源（现象→原因） |
| D 溯源 | GET | `/pfmea/forward` | 正向预测（原因→后果） |
| D 溯源 | GET | `/pfmea/steps/{step}` | 指定步骤失效清单 |
| D 溯源 | GET | `/pfmea/top` | RPN 最高的 N 条规则 |
| D 溯源 | GET | `/pfmea/layers` | 原因分层（空=分布统计；有 layer=过滤清单） |
| D 溯源 | GET | `/pfmea/stats` | 知识库统计 |
| D 溯源 | GET | `/pfmea/steps` | 过程步骤清单 |
| D 溯源 | GET | `/pfmea/variants` | 产品变体清单 |
| E 导入 | POST | `/import/documents` | 上传文档（仅 .xls/.xlsx） |
| E 导入 | GET | `/import/documents` | 导入文档列表 |
| E 导入 | GET | `/import/documents/{doc_id}` | 文档详情（含 draft/ai_modeling/summary） |
| E 导入 | POST | `/import/documents/{doc_id}/parse` | 本地解析 → draft |
| E 导入 | POST | `/import/documents/{doc_id}/llm-model` | 触发 LLM 建模（**异步**） |
| E 导入 | GET | `/import/documents/{doc_id}/model-preview` | AI 建模预览（确认前） |
| E 导入 | POST | `/import/documents/{doc_id}/confirm` | 人工确认批量入库 + 自动重建快照 |
| E 导入 | DELETE | `/import/documents/{doc_id}` | 删除导入记录 |
| E 导入 | GET | `/import/jobs` | 导入任务列表 |
| E 导入 | GET | `/import/jobs/{job_id}` | 任务详情 |
| F 维护 | POST | `/rebuild` | 从 DB 重建 JSON/JSON-LD 快照 |
| F 维护 | POST | `/seed` | 从 JSON 幂等导入存量知识 |
| G 导出 | GET | `/graph` | JSON-LD 图导出（namespace=seat/pfmea/all） |
| G 导出 | GET | `/schema` | 词汇表（seat + pfmea） |

---

## 3. A 实体管理 /entities

### 3.1 分页查询 `GET /entities`

**Query 参数**（全部可选）：

| 参数 | 类型 | 说明 |
|------|------|------|
| `entity_type` | string | 按类型过滤（见常量表），非法值返回 400 |
| `status` | string | `pending`/`confirmed`，非法值返回 400 |
| `source` | string | 数据来源：`pfmea`/`manual`/`import` |
| `keyword` | string | 名称/ID 模糊搜索 |
| `page` | int | 默认 1 |
| `page_size` | int | 默认 20，1-200 |

**响应示例**（`GET /entities?page_size=1`）：

```json
{
  "total": 171,
  "page": 1,
  "page_size": 1,
  "items": [
    {
      "id": 171,
      "entity_id": "ERR01",
      "entity_type": "defect",
      "name": "ERR01",
      "name_en": null,
      "description": null,
      "properties": {},
      "meta": {},
      "source": "pfmea",
      "status": "pending",
      "doc_id": null,
      "created_at": "2026-08-10T19:09:02",
      "updated_at": "2026-08-10T19:09:02"
    }
  ]
}
```

> 💡 `properties` / `meta` 为 JSON 对象（读接口已自动反序列化），前端可直接使用；写接口传 dict 即可。

### 3.2 实体详情 `GET /entities/{entity_id}`

**路径参数**: `entity_id`（如 `STP-OP130`、`ERR01`）

**响应示例**（`GET /entities/STP-OP999`）：

```json
{
  "id": 1860,
  "entity_id": "STP-OP999",
  "entity_type": "step",
  "name": "OP999 测试工位",
  "name_en": null,
  "description": "前端文档样例",
  "properties": { "line": "A" },
  "meta": { "cause_layer": "硬件层" },
  "source": "manual",
  "status": "confirmed",
  "doc_id": null,
  "created_at": "2026-08-10T19:34:40",
  "updated_at": "2026-08-10T19:34:40"
}
```

**错误**: 404 `{"detail":"实体 {entity_id} 不存在"}`

### 3.3 新建实体 `POST /entities`

**Body 参数**：

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `entity_id` | string | ✅ | 唯一 ID（如 `STP-OP999`） |
| `entity_type` | string | ✅ | 8 种类型之一 |
| `name` | string | ✅ | 名称 |
| `name_en` | string | - | 英文名 |
| `description` | string | - | 描述 |
| `properties` | object | - | 任意 JSON |
| `meta` | object | - | 元数据（cause_layer/station/defect_code 等） |
| `source` | string | - | 默认 `manual` |
| `status` | string | - | 默认 `pending` |
| `doc_id` | string | - | 关联导入文档 |

**请求示例**：

```bash
curl -X POST http://localhost:8000/api/ontology/entities \
  -H "Content-Type: application/json" \
  -d '{
    "entity_id": "STP-OP999",
    "entity_type": "step",
    "name": "OP999 测试工位",
    "description": "前端文档样例",
    "properties": {"line": "A"},
    "meta": {"cause_layer": "硬件层"},
    "source": "manual",
    "status": "confirmed"
  }'
```

**响应**（成功 200）：

```json
{ "success": true, "id": 1860 }
```

**错误**：400（`entity_id`/`name` 缺失、`entity_type`/`status` 非法）；409（ID 已存在，`{"detail":"Duplicate entry ..."}`）

### 3.4 更新实体 `PUT /entities/{entity_id}`

**Body**: 仅传入需要更新的字段（部分更新），字段规则同新建。`entity_id` 不可改（路径为准）。

**请求示例**：

```bash
curl -X PUT http://localhost:8000/api/ontology/entities/STP-OP999 \
  -H "Content-Type: application/json" \
  -d '{"name": "OP999 测试工位-改", "status": "pending"}'
```

**响应**：

```json
{ "success": true, "affected": 1 }
```

**错误**: 404（不存在）

### 3.5 删除实体 `DELETE /entities/{entity_id}`

⚠️ **前端注意**：删除会**直接删除实体本体**，但会先返回引用它的规则/关系清单。前端应：

1. 调用 DELETE；
2. 若 `referenced_by_rules` / `referenced_by_relationships` 非空，弹确认框提示「删除将影响 N 条规则 / M 条关系」；
3. 用户确认后仍需再删引用（或重新导入恢复）。

**响应示例**（有引用时）：

```json
{
  "success": true,
  "deleted": "ERR01",
  "referenced_by_rules": [],
  "referenced_by_relationships": [
    {
      "rel_id": "REL-FM-OP010-08-mappedToDefect-ERR01",
      "source_id": "FM-OP010-08",
      "target_id": "ERR01",
      "predicate": "mappedToDefect"
    }
  ]
}
```

**响应示例**（无引用时）：

```json
{ "success": true, "deleted": "STP-OP999", "referenced_by_rules": [], "referenced_by_relationships": [] }
```

**错误**: 404（不存在）

---

## 4. B 规则管理 /rules

### 4.1 分页查询 `GET /rules`

**Query 参数**（全部可选）：

| 参数 | 类型 | 说明 |
|------|------|------|
| `step` | string | 步骤过滤（如 `OP130`） |
| `status` | string | `pending`/`confirmed` |
| `keyword` | string | 原因/失效模式/后果模糊搜索 |
| `class` | string | 特性分类（alias=`class`） |
| `min_rpn` | int | 最小 RPN（≥1） |
| `sort_by` | string | `rpn`(默认)/`sev`/`occ`/`detect`/`id`，非法值返回 422 |
| `order` | string | `desc`(默认)/`asc`，非法值返回 422 |
| `page` / `page_size` | int | 分页（page_size 1-200 默认 20） |

**响应示例**（`GET /rules?sort_by=rpn&order=desc&page_size=1`）：

```json
{
  "total": 59,
  "page": 1,
  "page_size": 1,
  "items": [
    {
      "id": 12,
      "rule_id": "RULE-OP100110-11-01",
      "step": "OP100/110",
      "step_id": "STP-OP100110",
      "cause_id": "CAU-OP100110-11-01",
      "cause": "压衬套时， disc轴底部悬空",
      "failure_mode_id": "FM-OP100110-11",
      "failure_mode": "disc shaft fall off disc轴脱落",
      "effect_id": "EFF-OP100110-11",
      "effect": "无法进行焊接 影响客户安装May impact customer installation",
      "sev": 7, "occ": 2, "detect": 8, "rpn": 112,
      "class": null,
      "variants": ["3rd_IB_LH_RH", "3rd_OB_LH_RH", "2nd_60OB_7P_5P", "2nd_60IB", "2nd_40IB", "2nd_40OB_7P_5P"],
      "status": "confirmed",
      "doc_id": null,
      "created_at": "2026-08-10T19:09:02",
      "updated_at": "2026-08-10T19:09:02"
    }
  ]
}
```

### 4.2 规则详情 / 新建 / 更新 / 删除

- `GET /rules/{rule_id}` — 同上单条结构；404 不存在
- `POST /rules` — Body 必填 `rule_id`；`sev`/`occ`/`detect` 齐备时 **RPN 自动计算 = S×O×D**（也可显式传 `rpn` 覆盖）；`variants` 传 string 数组

**新建请求示例**：

```bash
curl -X POST http://localhost:8000/api/ontology/rules \
  -H "Content-Type: application/json" \
  -d '{
    "rule_id": "RULE-OP999-01-01",
    "step": "OP999",
    "step_id": "STP-OP999",
    "cause_id": "CAU-OP999-01-01",
    "cause": "测试原因",
    "failure_mode_id": "FM-OP999-01",
    "failure_mode": "测试失效模式",
    "effect_id": "EFF-OP999-01",
    "effect": "测试后果",
    "sev": 8, "occ": 3, "detect": 4,
    "variants": ["2nd_40IB"]
  }'
```

**响应**：`{ "success": true, "id": 60 }`（`rpn` 自动 = 8×3×4 = 96）

- `PUT /rules/{rule_id}` — 部分更新；**传入 sev/occ/detect 任一变化时自动重算 RPN**；404 不存在
- `DELETE /rules/{rule_id}` — 404 不存在

---

## 5. C 关系管理 /relationships

### 5.1 分页查询 `GET /relationships`

**Query 参数**（全部可选）：

| 参数 | 类型 | 说明 |
|------|------|------|
| `source_id` | string | 源实体过滤 |
| `target_id` | string | 目标实体过滤 |
| `predicate` | string | 9 种谓词之一，非法值返回 400 |
| `status` | string | `pending`/`confirmed` |
| `page` / `page_size` | int | 分页（page_size 1-500 默认 50） |

**响应示例**（`GET /relationships?predicate=occursAt&page_size=1`）：

```json
{
  "total": 31,
  "page": 1,
  "page_size": 1,
  "items": [
    {
      "id": 449,
      "rel_id": "REL-FM-60R-44-appliesTo-VAR-2nd_40OB_7P_5P",
      "source_id": "FM-60R-44",
      "target_id": "VAR-2nd_40OB_7P_5P",
      "predicate": "appliesTo",
      "properties": null,
      "status": "confirmed",
      "doc_id": null,
      "created_at": "2026-08-10T19:09:06",
      "updated_at": "2026-08-10T19:09:06"
    }
  ]
}
```

### 5.2 新建 / 更新 / 删除

- `POST /relationships` — Body 必填 `source_id`/`target_id`，`predicate` 必填且须在白名单；`rel_id` 可选（缺省自动生成 `REL-{source}-{predicate}-{target}`）；重复 (source,target,predicate) 返回 409
- `PUT /relationships/{rel_id}` — 部分更新；404 不存在
- `DELETE /relationships/{rel_id}` — 404 不存在

**新建请求示例**：

```bash
curl -X POST http://localhost:8000/api/ontology/relationships \
  -H "Content-Type: application/json" \
  -d '{
    "source_id": "FM-OP999-01",
    "target_id": "STP-OP999",
    "predicate": "occursAt",
    "status": "pending"
  }'
```

**响应**：`{ "success": true, "id": 450 }`

---

## 6. D PFMEA 溯源查询 /pfmea/*

> 所有溯源响应均为 `{"kind": "...", "items": [...], "count": N}` 结构（`layers`/`stats` 略有差异）。结果按 `match` 分数降序，精确命中（如缺陷码 `ERR01`）排最前。

### 6.1 反向溯源 `GET /pfmea/backward`

**参数**: `keyword`(必填，现象/失效模式/缺陷码) 、`variants`(可选)、`limit`(默认 15，1-100)

**请求**：`curl "http://localhost:8000/api/ontology/pfmea/backward?keyword=ERR01"`

**响应示例**（每条含完整规则字段 + `match` 匹配分）：

```json
{
  "kind": "backward",
  "items": [
    {
      "cause": "压衬套时， disc轴底部悬空",
      "causeId": "CAU-OP100110-11-01",
      "layer": "硬件层",
      "failureMode": "disc shaft fall off disc轴脱落",
      "effect": "无法进行焊接 影响客户安装May impact customer installation",
      "step": "OP100/110",
      "sev": 7, "occ": 2, "detect": 8, "rpn": 112,
      "class": null,
      "match": 10,
      "variants": ["3rd_IB_LH_RH", "3rd_OB_LH_RH", "2nd_60OB_7P_5P", "2nd_60IB", "2nd_40IB", "2nd_40OB_7P_5P"]
    }
  ],
  "count": 10
}
```

### 6.2 正向预测 `GET /pfmea/forward`

**参数**: `keyword`(必填，原因/参数关键词) 、`variants`、`limit`

**请求**：`curl "http://localhost:8000/api/ontology/pfmea/forward?keyword=%E7%84%8A%E6%8E%A5%E5%8F%82%E6%95%B0"`（= 焊接参数）

**响应**：结构与 backward 相同（`kind: "forward"`），每条含 `cause → failureMode → effect` 链。

### 6.3 指定步骤失效清单 `GET /pfmea/steps/{step}`

**请求**：`curl "http://localhost:8000/api/ontology/pfmea/steps/OP130"`

**响应示例**（按 RPN 降序，字段名略有不同——用 `name` 而非 `failureMode`）：

```json
{
  "kind": "by_step",
  "items": [
    {
      "id": "FM-OP130-39",
      "name": "漏测试及打标miss test and marking",
      "step": "OP130",
      "function": "",
      "sev": 7, "occ": 2, "detect": 6, "rpn": 84,
      "class": "",
      "effect": "顾客不满意Customer dissatisfaction",
      "variants": ["3rd_IB_LH_RH", "3rd_OB_LH_RH", "2nd_60OB_7P_5P", "2nd_60IB", "2nd_40IB", "2nd_40OB_7P_5P"]
    }
  ],
  "count": 9
}
```

### 6.4 RPN 高优风险 `GET /pfmea/top`

**参数**: `n`(默认 10，1-100)、`variants`

**请求**：`curl "http://localhost:8000/api/ontology/pfmea/top?n=5"`

**响应**：`{"kind":"top","items":[{id, step, stepId, cause, causeId, failureMode, failureModeId, effect, effectId, sev, occ, detect, rpn, class, variants}...],"count":5}`

### 6.5 原因分层 `GET /pfmea/layers`

- 无 `layer` 参数 → 返回分层分布统计（同 stats）
- 带 `layer`（`硬件层`/`参数层`/`工况层`/`运维层`）→ 返回该层规则清单

**请求**：`curl "http://localhost:8000/api/ontology/pfmea/layers?layer=%E5%8F%82%E6%95%B0%E5%B1%82"`（= 参数层）

### 6.6 知识库统计 `GET /pfmea/stats`

**请求**：`curl "http://localhost:8000/api/ontology/pfmea/stats"`

**响应示例**（前端大屏数字卡片直接使用）：

```json
{
  "kind": "stats",
  "stats": {
    "steps": 10,
    "variants": 6,
    "failureModes": 44,
    "causes": 59,
    "effects": 44,
    "rules": 59,
    "causeLayers": { "运维层": 25, "参数层": 15, "硬件层": 10, "工况层": 9 },
    "topRpnRules": [
      {
        "id": "RULE-OP100110-11-01",
        "step": "OP100/110",
        "stepId": "STP-OP100110",
        "causeId": "CAU-OP100110-11-01",
        "cause": "压衬套时， disc轴底部悬空",
        "failureModeId": "FM-OP100110-11",
        "failureMode": "disc shaft fall off disc轴脱落",
        "effectId": "EFF-OP100110-11",
        "effect": "无法进行焊接 影响客户安装May impact customer installation",
        "sev": 7, "occ": 2, "detect": 8, "rpn": 112,
        "class": null,
        "variants": ["3rd_IB_LH_RH", "3rd_OB_LH_RH", "2nd_60OB_7P_5P", "2nd_60IB", "2nd_40IB", "2nd_40OB_7P_5P"]
      }
    ]
  },
  "causeLayers": { "运维层": 25, "参数层": 15, "硬件层": 10, "工况层": 9 }
}
```

> 💡 `stats` 与 `causeLayers` 顶层字段重复分层数据，兼容两种取法。

### 6.7 步骤清单 / 变体清单

**`GET /pfmea/steps`**：

```json
{
  "kind": "steps",
  "items": [
    { "id": "STP-10R", "name": "10R", "controlPlan": [{ "no": "10R", "name": "接收原材料 receive raw material", "spec": "包装无破损， 零件无损坏 no damage on package and parts", "class": "", ... }] }
  ],
  "count": 10
}
```

**`GET /pfmea/variants`**：

```json
{
  "kind": "variants",
  "items": [
    { "id": "VAR-3rd_IB_LH_RH", "name": "三代 IB 内板 LH/RH", "part": "K8 IB LH/RH Recliner assy", "sheet": 0, "customerParts": ["FC00AAS93942", "FC00AAS93925"] }
  ],
  "count": 6
}
```

---

## 7. E 文档导入 + LLM 建模 /import/*

### 7.1 状态机

```mermaid
flowchart LR
    U[uploaded] --> P[drafted] --> A[ai_drafted] --> C[confirmed]
    U -.解析失败.-> F[failed]
    P -.LLM失败.-> F[failed]
    A -.确认失败.-> F[failed]
```

### 7.2 上传文档 `POST /import/documents`（multipart）

**参数**: `file`（文件字段名，仅 `.xls`/`.xlsx`，其他扩展名返回 400）

```bash
curl -X POST http://localhost:8000/api/ontology/import/documents \
  -F "file=@skills/ontology/Rev_A_Updated_20170111.xls"
```

**响应**：

```json
{
  "success": true,
  "doc_id": "716f8216-f39f-43ed-9296-cc872e60c497",
  "file_name": "Rev_A_Updated_20170111.xls",
  "file_type": "xls",
  "status": "uploaded",
  "next": ["POST /api/ontology/import/documents/{doc_id}/parse"]
}
```

**错误**: 400 `{"detail":"仅支持 .xls / .xlsx 文档（收到: .pdf）"}`

### 7.3 导入文档列表 `GET /import/documents`

**Query 参数**: `status`(5 种文档状态)、`page`、`page_size`（1-200 默认 20）

**响应示例**（列表不含 draft 大字段，用 `draft_size` 表示 draft 键数）：

```json
{
  "total": 1,
  "page": 1,
  "page_size": 20,
  "items": [
    {
      "doc_id": "716f8216-f39f-43ed-9296-cc872e60c497",
      "file_name": "Rev_A_Updated_20170111.xls",
      "file_type": "xls",
      "status": "confirmed",
      "error": null,
      "draft_size": 7,
      "created_at": "2026-08-10T19:12:19",
      "updated_at": "2026-08-10T19:12:40"
    }
  ]
}
```

### 7.4 文档详情 `GET /import/documents/{doc_id}`

**用途**: LLM 建模期间的**轮询端点**——轮询至 `status=ai_drafted` 或 `failed`。

**响应示例**（`draft`/`ai_modeling` 为 JSON 对象，`summary` 由服务端实时计算）：

```json
{
  "id": 1,
  "doc_id": "716f8216-f39f-43ed-9296-cc872e60c497",
  "file_name": "Rev_A_Updated_20170111.xls",
  "file_path": "data/ontology_imports/716f8216-f39f-43ed-9296-cc872e60c497.xls",
  "file_type": "xls",
  "status": "ai_drafted",
  "draft": { "steps": [...], "variants": [...], "failureModes": [...], "causes": [...], "effects": [...], "rules": [...], "controlCharacteristics": [...] },
  "ai_modeling": {
    "summary": "本次建模建议主要针对失效模式与缺陷码/工位码的映射补全，以及部分原因分层与文本描述不一致的修正。",
    "entityMappings": [
      { "draftEntityId": "FM-10R-01", "mappedToDefect": "ERR03", "mappedToStation": null, "reason": "零件损坏属于装配类缺陷，建议映射到 ERR03。" }
    ],
    "relationshipSuggestions": [
      { "sourceId": "FM-10R-01", "targetId": "ERR03", "predicate": "mappedToDefect", "reason": "失效模式与缺陷码建立映射关系，便于与报警联动查询。" }
    ],
    "classificationFixes": [
      { "draftEntityId": "CAU-10R-01-01", "field": "causeLayer", "from": "hardware", "to": "condition", "reason": "运输过程中的损坏属于外部环境工况，应归入工况层。" }
    ]
  },
  "error": null,
  "created_at": "2026-08-10T19:12:19",
  "updated_at": "2026-08-10T19:12:40",
  "summary": { "steps": 10, "variants": 6, "failureModes": 44, "causes": 59, "effects": 44, "rules": 59, "causeLayers": {...}, "topRpnRules": [...] }
}
```

**错误**: 404（doc_id 不存在）

### 7.5 本地解析 `POST /import/documents/{doc_id}/parse`

**同步**执行（xls 解析快，可阻塞等待）。

```bash
curl -X POST http://localhost:8000/api/ontology/import/documents/716f8216-f39f-43ed-9296-cc872e60c497/parse
```

**响应**：

```json
{
  "success": true,
  "doc_id": "716f8216-f39f-43ed-9296-cc872e60c497",
  "job_id": "9f2a2b1e-...",
  "status": "drafted",
  "summary": { "steps": 10, "variants": 6, "failureModes": 44, "causes": 59, "effects": 44, "rules": 59, "causeLayers": {"运维层":25,"参数层":15,"硬件层":10,"工况层":9}, "topRpnRules": [...] },
  "next": ["POST /api/ontology/import/documents/{doc_id}/llm-model", "POST /api/ontology/import/documents/{doc_id}/confirm"]
}
```

**错误**: 400（解析失败，`{"detail":"..."}`，文档转 failed）

### 7.6 触发 LLM 建模 `POST /import/documents/{doc_id}/llm-model`

**异步**执行：立即返回 job_id，LLM 在后台运行（DeepSeek，可能耗时 10-60 秒）。

```bash
curl -X POST http://localhost:8000/api/ontology/import/documents/716f8216-f39f-43ed-9296-cc872e60c497/llm-model
```

**响应**：

```json
{
  "success": true,
  "doc_id": "716f8216-f39f-43ed-9296-cc872e60c497",
  "job_id": "be6ab84e-0078-43b6-be66-bf3c470b55e3",
  "status": "running",
  "poll": "GET /api/ontology/import/documents/716f8216-f39f-43ed-9296-cc872e60c497"
}
```

**前端轮询模式**（建议每 3-5s）：

```javascript
// 伪代码
async function pollModeling(docId) {
  for (;;) {
    const doc = await api.get(`/import/documents/${docId}`);
    if (doc.status === "ai_drafted") return doc;      // 成功
    if (doc.status === "failed") throw new Error(doc.error);
    await sleep(3000);
  }
}
```

**错误**: 400（`{"detail":"尚未解析文档，请先执行 parse"}`——未 parse 直接调用时）

### 7.7 建模预览 `GET /import/documents/{doc_id}/model-preview`

确认入库前的前端预览页数据源：draft 摘要 + AI 建议 + 预览数据。

```bash
curl http://localhost:8000/api/ontology/import/documents/716f8216-f39f-43ed-9296-cc872e60c497/model-preview
```

**响应**：

```json
{
  "doc_id": "716f8216-f39f-43ed-9296-cc872e60c497",
  "status": "ai_drafted",
  "summary": { "steps": 10, "variants": 6, "failureModes": 44, "causes": 59, "effects": 44, "rules": 59, "causeLayers": {...}, "topRpnRules": [...] },
  "ai_modeling": { "summary": "...", "entityMappings": [...], "relationshipSuggestions": [...], "classificationFixes": [...] },
  "preview": {
    "failureModes": [ { "id": "FM-10R-01", "step": "10R", "name": "零件损坏", "mappedDefect": "ERR03", "class": "", "rpn": 36 } ],
    "causes": [ { "id": "CAU-10R-01-01", "name": "运输损坏", "layer": "工况层" } ],
    "rules": [ ... 前 20 条规则 ... ]
  }
}
```

**错误**: 400（未 parse）；404（doc 不存在）

### 7.8 人工确认入库 `POST /import/documents/{doc_id}/confirm`

把 draft 批量入库（**幂等 upsert**），文档转 `confirmed`，并**自动重建** JSON/JSON-LD 快照。

```bash
curl -X POST http://localhost:8000/api/ontology/import/documents/716f8216-f39f-43ed-9296-cc872e60c497/confirm
```

**响应**：

```json
{
  "success": true,
  "doc_id": "716f8216-f39f-43ed-9296-cc872e60c497",
  "job_id": "5c2eaa63-...",
  "result": { "entities": 171, "rules": 59, "relationships": 449 },
  "rebuild": {
    "success": true,
    "source": "doc:716f8216-f39f-43ed-9296-cc872e60c497",
    "written": ["/root/projects/shiyu_project/deepagent_plc/skills/ontology/data/pfmea_knowledge.json", "/root/projects/shiyu_project/deepagent_plc/skills/ontology/data/pfmea_knowledge.jsonld"],
    "stats": { "steps": 10, "variants": 6, "failureModes": 44, "causes": 59, "effects": 44, "rules": 59, "causeLayers": { "运维层": 25, "参数层": 15, "硬件层": 10, "工况层": 9 } }
  }
}
```

> ⚠️ 确认时**默认不自动应用 AI 建议**（ai_modeling 仅供人工参考）；如需应用请通过 CRUD 接口手动调整，或重新导入后人工核对。

### 7.9 删除导入记录 `DELETE /import/documents/{doc_id}`

删除文档记录并清理磁盘文件（**已入库的本体数据保留**）。

**响应**：`{"success": true, "deleted": "716f8216-..."}`

**错误**: 404

### 7.10 导入任务查询 `GET /import/jobs` / `GET /import/jobs/{job_id}`

**Query 参数**: `doc_id`、`job_type`(parse/llm_model/confirm)、`status`(running/success/failed)、`page`、`page_size`

**响应**（`GET /import/jobs?page_size=10`）：

```json
{
  "total": 0,
  "page": 1,
  "page_size": 10,
  "items": []
}
```

单条结构（成功后）：`{"id": 1, "job_id": "...", "doc_id": "...", "job_type": "parse", "status": "success", "detail": {"summary": {...}}, "created_at": "...", "finished_at": "..."}`

**错误**: 400（job_type/status 非法）；404（job_id 不存在）

---

## 8. F 快照重建 / 存量种子 /rebuild /seed

### 8.1 重建快照 `POST /rebuild`

从 DB 最新已确认数据重建 `pfmea_knowledge.json` + `.jsonld`（供只读图谱与溯源端点消费）。

```bash
curl -X POST http://localhost:8000/api/ontology/rebuild
```

**响应**：

```json
{
  "success": true,
  "source": "doc:716f8216-f39f-43ed-9296-cc872e60c497",
  "written": ["/root/projects/shiyu_project/deepagent_plc/skills/ontology/data/pfmea_knowledge.json", "/root/projects/shiyu_project/deepagent_plc/skills/ontology/data/pfmea_knowledge.jsonld"],
  "stats": { "steps": 10, "variants": 6, "failureModes": 44, "causes": 59, "effects": 44, "rules": 59, "causeLayers": { "运维层": 25, "参数层": 15, "硬件层": 10, "工况层": 9 } }
}
```

### 8.2 存量种子导入 `POST /seed`

从 `skills/ontology/data/pfmea_knowledge.json` 幂等导入（实体+规则+关系），服务启动时自动执行，也可手动触发修复。

```bash
curl -X POST http://localhost:8000/api/ontology/seed
```

**响应**：

```json
{
  "success": true,
  "entities": 171,
  "rules": 59,
  "relationships": 449,
  "ai_suggestions_applied": 0,
  "ai_modeling_note": null,
  "errors": []
}
```

---

## 9. G 图谱与词汇表导出（v2.0 增强）

### 9.1 JSON-LD 图导出 `GET /graph?namespace=seat|pfmea|all`

| namespace | 说明 |
|-----------|------|
| `seat`（默认） | 座椅产线拓扑本体（101 实体 / 669 三元组） |
| `pfmea` | PFMEA 因果知识图谱（219 节点） |
| `all` | 合并两张图（**320 节点**），`stats` 分 `seat`/`pfmea` 两个键 |

```bash
curl "http://localhost:8000/api/ontology/graph?namespace=all"
```

**响应**（`namespace=all`）：

```json
{
  "stats": {
    "seat": { "station": 11, "auxiliary": 3, "equipment": 5, "material": 6, "product": 4, "defect": 3, "measurement": 68, "total_triples": 669, "total_entities": 101, "built_at": "2026-08-10T11:15:46.006209+00:00", "namespaces": {...} },
    "pfmea": { "kind": "stats", "stats": { "steps": 10, "variants": 6, "failureModes": 44, "causes": 59, "effects": 44, "rules": 59, "causeLayers": {...}, "topRpnRules": [...] } }
  },
  "graph": {
    "@context": {},
    "@graph": [
      { "@id": "http://shiyu.local/seat-line/id/field.recliner_left_present", "@type": ["http://shiyu.local/seat-line/MeasurementProperty"], "http://shiyu.local/seat-line/fieldAggregation": [{ "@value": "last" }], ... }
    ]
  },
  "namespaces": ["seat", "pfmea"]
}
```

**前端渲染提示**：`@graph` 为 JSON-LD 平铺节点数组，`@type` 是数组；渲染 ECharts graph 时需将每个节点的 `@id`（或末段）作为 id、`@type` 作为 category、键为 `@id`/`@type`/`@context` 之外的对象属性作为边（指向 `{"@id": ...}`）。

### 9.2 词汇表 `GET /schema`

**响应**（新增 `pfmea` 键）：

```json
{
  "namespaces": {...},
  "classes": {...},
  "properties": {...},
  "field_properties": {...},
  "edge_labels": {...},
  "field_semantics": {...},
  "meta": {...},
  "pfmea": {
    "namespaces": { "pfmea": "http://shiyu.local/pfmea#", "pfmeaid": "http://shiyu.local/pfmea-id#" },
    "classes": { "ProcessStep": "过程步骤（OP010/OP100/110/OP120/OP130/50R 等 ）", "FailureMode": "失效模式", "FailureCause": "失效原因/机理", "FailureEffect": "失效后果", "ProductVariant": "产品变体（3rd_IB/3rd_OB/2nd_60OB/2nd_60IB/2nd_40IB/2..." },
    "properties": { "causes": "原因 → 失效模式（因果链核心）", "resultsIn": " 失效模式 → 失效后果", "occursAt": "失效模式 → 过程步骤", "controlledBy": "过程步骤 → 控制特性", "preventedBy": "失效模式 → 预防控制", "detectedBy": "失效模式 → 探测控制", "appliesTo": "失效模式 → 产品变..." },
    "entityTypes": ["step", "variant", "failure_mode", "cause", "effect", "device", "defect", "parameter"],
    "causeLayers": { "hardware": "硬件层", "parameter": "参数层", "condition": "工况层", "operation": "运维层" },
    "defectCodes": { "ERR01": "焊接", "ERR02": "尺寸", "ERR03": "装配" }
  }
}
```

> ⚠️ `pfmea.classes` / `pfmea.properties` / `pfmea.causeLayers` / `pfmea.defectCodes` 均为 **dict**（非数组），前端遍历用 `Object.entries()`。

---

## 10. 典型调用流程

### 10.1 文档导入全链路（5 步向导，含 curl 样例）

```bash
# ① 上传（multipart）→ 得到 doc_id
DOC=$(curl -s -X POST http://localhost:8000/api/ontology/import/documents \
  -F "file=@skills/ontology/Rev_A_Updated_20170111.xls" | python3 -c "import sys,json; print(json.load(sys.stdin)['doc_id'])")
echo $DOC

# ② 解析（同步）
curl -s -X POST http://localhost:8000/api/ontology/import/documents/$DOC/parse

# ③ 触发 LLM 建模（异步，立即返回 job_id）
curl -s -X POST http://localhost:8000/api/ontology/import/documents/$DOC/llm-model

# ④ 轮询文档状态直至 ai_drafted / failed（每 3~5s）
curl -s http://localhost:8000/api/ontology/import/documents/$DOC

# ⑤ 预览 AI 建议
curl -s http://localhost:8000/api/ontology/import/documents/$DOC/model-preview

# ⑥ 人工确认入库（自动重建快照）
curl -s -X POST http://localhost:8000/api/ontology/import/documents/$DOC/confirm

# ⑦ 验证：溯源查询 + 图谱合并
curl -s "http://localhost:8000/api/ontology/pfmea/backward?keyword=ERR01"
curl -s "http://localhost:8000/api/ontology/graph?namespace=all"
```

### 10.2 溯源根因分析（报警联动）

```bash
# 报警码 → 反向溯源
curl "http://localhost:8000/api/ontology/pfmea/backward?keyword=ERR01&variants=2nd_40IB"
# 按步骤查看失效
curl "http://localhost:8000/api/ontology/pfmea/steps/OP130"
# 质量大屏 Top 风险
curl "http://localhost:8000/api/ontology/pfmea/top?n=10"
# 原因分层（参数层）
curl "http://localhost:8000/api/ontology/pfmea/layers?layer=%E5%8F%82%E6%95%B0%E5%B1%82"
```

### 10.3 知识库表格 CRUD（实体/规则/关系）

```bash
# 列表
curl "http://localhost:8000/api/ontology/entities?entity_type=failure_mode&status=confirmed&page=1&page_size=20"
curl "http://localhost:8000/api/ontology/rules?sort_by=rpn&order=desc&min_rpn=80&page=1&page_size=20"
curl "http://localhost:8000/api/ontology/relationships?predicate=mappedToDefect&page=1&page_size=50"
# 新建/更新/删除
curl -X POST   http://localhost:8000/api/ontology/entities  -H "Content-Type: application/json" -d '{"entity_id":"STP-OP999","entity_type":"step","name":"OP999"}'
curl -X PUT    http://localhost:8000/api/ontology/entities/STP-OP999 -H "Content-Type: application/json" -d '{"name":"OP999 改"}'
curl -X DELETE http://localhost:8000/api/ontology/entities/STP-OP999
```

---

## 11. 错误码表与前端处理建议

| 状态码 | 场景 | 响应体 | 前端处理建议 |
|--------|------|--------|--------------|
| 400 | 参数缺失/非法类型/非法状态/非法谓词/非法扩展名/解析失败/未 parse 就 llm-model | `{"detail": "..."}` | 提示具体错误文案；表单标红对应字段 |
| 404 | 资源不存在（实体/规则/关系/文档/任务） | `{"detail": "{id} 不存在"}` | 提示「记录已删除或不存在」，刷新列表 |
| 409 | 唯一键冲突（实体 ID/规则 ID/关系 (source,target,predicate) 重复、文档登记失败） | `{"detail": "Duplicate entry ..."}` | 提示「已存在相同 ID」 |
| 422 | `sort_by`/`order` 非法（FastAPI Query pattern 校验）、分页越界 | `{"detail": [...]}` | 前端下拉限定合法值，不会触发 |
| 500 | 服务器内部错误（解析异常/LLM 失败等） | `{"detail": "解析失败: ..."}` | 提示「服务异常，请稍后重试」，文档状态查 `GET /import/documents/{doc_id}` |

**其它约定**：
- 成功写操作统一返回 `{"success": true, ...}`；列表统一 `{total, page, page_size, items}`。
- 溯源/统计端点统一 `{"kind": "...", "items"/"stats", "count"}`。
- LLM 建模为**异步**：`llm-model` 返回后必须轮询文档详情，禁止同步等待响应体。
- 删除实体/关系前务必检查 DELETE 响应中的 `referenced_by_*` 引用清单并弹窗确认。
