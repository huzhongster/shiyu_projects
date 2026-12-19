# 汽车座椅产线 — 本体层 API 接口文档

> **版本**: v2.0（v1.0 之上增补：本体知识管理 CRUD + PFMEA 溯源 + 文档导入/LLM 建模）  
> **更新日期**: 2026-08-07  
> **Base URL**: `http://<host>:8000`  
> **API Prefix**: `/api/ontology`  
> **面向对象**: 前端开发 / 语义查询 / 智能体集成 / 影响分析 / 知识工程

---

## 目录

1. [系统概述](#1-系统概述)
2. [通用说明](#2-通用说明)
3. [本体词汇（命名空间 / 类 / 属性）](#3-本体词汇命名空间--类--属性)
4. [接口总览](#4-接口总览)
5. [接口详情](#5-接口详情)
   - [5.1 GET /api/ontology/schema](#51-get-apiontologyschema) — 本体模式
   - [5.2 GET /api/ontology/query](#52-get-apiontologyquery) — SPARQL 语义查询
   - [5.3 GET /api/ontology/fields](#53-get-apiontologyfields) — 字段语义字典
   - [5.4 GET /api/ontology/impact/{device_id}](#54-get-apiontologyimpactdevice_id) — 影响传播
   - [5.5 GET /api/ontology/graph](#55-get-apiontologygraph) — JSON-LD 图导出
6. [SPARQL 查询示例](#6-sparql-查询示例)
7. [错误码说明](#7-错误码说明)
8. [前端集成示例（ECharts 图谱可视化）](#8-前端集成示例echarts-图谱可视化)
9. [附录：字段语义说明](#9-附录字段语义说明)

---

## 1. 系统概述

本体层（Ontology Layer）在既有**拓扑查询**（`/api/seat/*`）与**时序数据**（InfluxDB）之上，提供**语义化查询**能力：

```mermaid
flowchart LR
    A[前端 / 智能体] -->|HTTP GET| B[本体层路由<br/>/api/ontology/*]
    B --> C1[SPARQL 语义查询<br/>OntologyGraph]
    B --> C2[影响传播<br/>停机估算 + 产能损失]
    B --> C3[字段语义字典<br/>field_semantics]
    C1 --> D[(seat_line_ontology.jsonld<br/>RDF 图 101 实体 / 669 三元组)]
    C2 --> E[(InfluxDB<br/>status / alarm_code)]
    D --> F[(seat_line_topology.json<br/>单一事实源)]
```

| 能力 | 数据来源 | 说明 |
|------|---------|------|
| 本体模式 | `skills/ontology/scripts/ontology_vocab.py` | 命名空间、类（Station/Equipment/...）、对象属性定义 |
| RDF 图 | `build_ontology.py` 从 `seat_line_topology.json` 生成 | JSON-LD 序列化，101 实体 / 669 三元组 |
| SPARQL 查询 | rdflib 内存图 | SELECT-only，自动注入 LIMIT，护栏拒绝写操作 |
| 影响传播 | InfluxDB `status`/`alarm_code`（Tag 列） | 设备→工位→下游链 + 停机/产能损失估算 |
| 字段语义 | `seat_line_topology.json` `field_semantics` | 81 字段的语义类别 / 存储类别 / 单位 / 聚合方式 |

**与 `/api/seat/*` 的关系**：`/api/seat` 提供**结构/时序**查询（直接拓扑遍历、InfluxDB 原始数据）；`/api/ontology` 提供**语义**查询（SPARQL 图推理、影响传播、字段语义字典）。两者共享同一份 `seat_line_topology.json` 单一事实源。

---

## 2. 通用说明

- 所有响应均为 `application/json`。
- SPARQL 查询需提供 `PREFIX` 声明（或直接使用完整 IRI）。
- `lost_output_est` 为**估算值**，响应中 `est: true` 标记，前端需提示「估算」。
- 本体实例 URI 统一为 `http://shiyu.local/seat-line/id/<设备ID>`，如 `http://shiyu.local/seat-line/id/FS02`。

### 已知设备 ID 与类型

| 类型 | ID 列表 |
|------|---------|
| 工艺工位 (Station) | FS01 ~ FS11 |
| 辅助区 (Auxiliary) | A01 滑轨装配区 / A02 返修区 / A03 原料料架仓储区 |
| 设备 (Equipment) | EQ01 焊接机器人 / EQ02 变位机 / EQ03 视觉检测 / EQ04 输送线 / EQ05 涂胶机 |
| 物料 (Material) | M01 ~ M06 |
| 产品 (Product) | P01 ~ P04 |
| 不良类型 (Defect) | ERR01 焊点缺陷 / ERR02 尺寸偏差 / ERR03 表面不良 |

---

## 3. 本体词汇（命名空间 / 类 / 属性）

### 命名空间

| 前缀 | IRI |
|------|-----|
| `seat` | `http://shiyu.local/seat-line/` |
| `seatid` | `http://shiyu.local/seat-line/id/` |

### 类

| key | 类 IRI | 含义 |
|-----|--------|------|
| `station` | `seat:Station` | 工艺工位 |
| `auxiliary` | `seat:Auxiliary` | 辅助区 |
| `equipment` | `seat:Equipment` | 设备 |
| `material` | `seat:Material` | 物料 |
| `product` | `seat:Product` | 产品 |
| `defect` | `seat:Defect` | 不良类型 |
| `measurement` | `seat:MeasurementProperty` | 测量字段语义 |

### 对象属性

| key | 属性 IRI | 语义 | 示例 |
|-----|----------|------|------|
| `process_flow` | `seat:processFlowTo` | 工艺流转（`owl:TransitiveProperty`） | `seatid:FS02 seat:processFlowTo seatid:FS03` |
| `installed_at` | `seat:installedAt` | 设备搭载于工位 | `seatid:EQ01 seat:installedAt seatid:FS02` |
| `supplies` | `seat:supplies` | 辅助区供给工位 | `seatid:A01 seat:supplies seatid:FS01` |
| `material_input` | `seat:materialInput` | 物料投入工位 | `seatid:M01 seat:materialInput seatid:FS01` |
| `produces` | `seat:produces` | 工位产出产品 | `seatid:FS02 seat:produces seatid:P01` |
| `defect_flow` | `seat:defectFlowTo` | 检出不良输送到返修区 | `seatid:FS03 seat:defectFlowTo seatid:A02` |
| `defect_produces` | `seat:defectProduces` | 工位产生的不良类型 | `seatid:FS03 seat:defectProduces seatid:ERR01` |
| `rework_return` | `seat:reworkReturn` | 返修合格后回流工位 | `seatid:A02 seat:reworkReturn seatid:FS03` |
| `has_field` | `seat:hasField` | 工位监测字段（多值） | `seatid:FS02 seat:hasField seatid:field.output_count` |
| `takt_time` | `seat:taktTime` | 工位节拍时间（秒，数据属性） | `seatid:FS02 seat:taktTime 90.0` |

> `processFlowTo` 声明为 `owl:TransitiveProperty`：语义上 `FS02→FS03→FS04` 蕴含 `FS02→FS04`，前端可用 `/api/ontology/impact/{device_id}` 直接获取传递闭包下游链（含深度）。

---

## 4. 接口总览

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/ontology/schema` | 本体模式：命名空间 / 类 / 属性 / 字段语义 |
| GET | `/api/ontology/query?q=<sparql>&limit=` | 执行 SPARQL 查询（SELECT-only） |
| GET | `/api/ontology/fields` | 全部字段语义字典 |
| GET | `/api/ontology/impact/{device_id}?lookback=` | 设备故障影响传播 + 产能损失估算 |
| GET | `/api/ontology/graph` | JSON-LD 全量图导出 + 统计 |

---

## 5. 接口详情

### 5.1 GET /api/ontology/schema

本体模式：返回命名空间、类、对象属性、字段语义、产线元信息。

**请求参数**: 无

**响应示例**:

```json
{
  "namespaces": {
    "seat": "http://shiyu.local/seat-line/",
    "seatid": "http://shiyu.local/seat-line/id/"
  },
  "classes": {
    "station": "http://shiyu.local/seat-line/Station",
    "auxiliary": "http://shiyu.local/seat-line/Auxiliary",
    "equipment": "http://shiyu.local/seat-line/Equipment",
    "material": "http://shiyu.local/seat-line/Material",
    "product": "http://shiyu.local/seat-line/Product",
    "defect": "http://shiyu.local/seat-line/Defect",
    "measurement": "http://shiyu.local/seat-line/MeasurementProperty"
  },
  "properties": {
    "process_flow": "http://shiyu.local/seat-line/processFlowTo",
    "installed_at": "http://shiyu.local/seat-line/installedAt",
    "supplies": "http://shiyu.local/seat-line/supplies",
    "material_input": "http://shiyu.local/seat-line/materialInput",
    "produces": "http://shiyu.local/seat-line/produces",
    "defect_flow": "http://shiyu.local/seat-line/defectFlowTo",
    "defect_produces": "http://shiyu.local/seat-line/defectProduces",
    "rework_return": "http://shiyu.local/seat-line/reworkReturn",
    "has_field": "http://shiyu.local/seat-line/hasField",
    "takt_time": "http://shiyu.local/seat-line/taktTime"
  },
  "field_properties": {
    "semantics": "http://shiyu.local/seat-line/fieldSemantics",
    "storage_class": "http://shiyu.local/seat-line/fieldStorageClass",
    "unit": "http://shiyu.local/seat-line/fieldUnit",
    "aggregation": "http://shiyu.local/seat-line/fieldAggregation"
  },
  "edge_labels": {
    "process_flow": "工艺流转",
    "installed_at": "搭载设备",
    "supplies": "供给物料",
    "material_input": "投入工位",
    "produces": "产出",
    "defect_flow": "检出不良输送至",
    "defect_produces": "产生不良品类型",
    "rework_return": "返修合格后回流至",
    "has_field": "监测字段"
  },
  "field_semantics": {
    "output_fields": {
      "FS01": "load_count",
      "FS02": "output_count",
      "FS03": "ok_count",
      "FS04": "load_count",
      "FS05": "output_count",
      "FS06": "output_count",
      "FS07": "output_count",
      "FS08": "sequence",
      "FS09": "ok_count",
      "FS10": "ok_count",
      "FS11": "total_output_today",
      "A01": "slide_rail_assy_count",
      "A02": "completed_rework_count"
    },
    "fields": {
      "output_count": {
        "semantics": "cumulative",
        "storage_class": "field",
        "unit": "件",
        "aggregation": "last"
      },
      "weld_current_a": {
        "semantics": "instant",
        "storage_class": "field",
        "unit": "A",
        "aggregation": "mean"
      }
    }
  },
  "meta": {
    "takt_time_s": 90,
    "line_name": "汽车座椅焊装线",
    "version": "1.0"
  }
}
```

---

### 5.2 GET /api/ontology/query

执行 **SELECT-only** SPARQL 查询（rdflib 内存图）。

**请求参数**:

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `q` | string | 是 | - | SPARQL SELECT 语句 |
| `limit` | int | 否 | 100 | 结果行数上限（1~500） |

**安全护栏**:
- 仅允许 `SELECT`；`INSERT / DELETE / CONSTRUCT / DESCRIBE / ASK / UPDATE` 一律拒绝，返回 `400`。
- 查询未写 `LIMIT` 时自动注入（取 `limit` 参数，上限 500）。

**响应格式**（每一行值为 `{type, value, lang?, datatype?}`）:

```json
{
  "vars": ["eq", "st"],
  "rows": [
    {
      "eq": { "type": "uri", "value": "http://shiyu.local/seat-line/id/EQ01" },
      "st": { "type": "uri", "value": "http://shiyu.local/seat-line/id/FS02" }
    }
  ],
  "count": 1
}
```

**请求示例**:

```bash
curl -G "http://localhost:8000/api/ontology/query" \
  --data-urlencode "q=PREFIX seat: <http://shiyu.local/seat-line/> PREFIX seatid: <http://shiyu.local/seat-line/id/> SELECT ?st WHERE { seatid:EQ01 seat:installedAt ?st }"
```

> 更多示例见 [第 6 章](#6-sparql-查询示例)。

---

### 5.3 GET /api/ontology/fields

全部字段语义字典（来自 `field_semantics` 单一事实源）。

**请求参数**: 无

**响应示例**:

```json
{
  "count": 81,
  "output_fields": {
    "FS01": "load_count",
    "FS02": "output_count",
    "FS03": "ok_count",
    "FS04": "load_count",
    "FS05": "output_count",
    "FS06": "output_count",
    "FS07": "output_count",
    "FS08": "sequence",
    "FS09": "ok_count",
    "FS10": "ok_count",
    "FS11": "total_output_today",
    "A01": "slide_rail_assy_count",
    "A02": "completed_rework_count"
  },
  "fields": [
    {
      "field": "output_count",
      "semantics": "cumulative",
      "storage_class": "field",
      "unit": "件",
      "aggregation": "last"
    },
    {
      "field": "weld_current_a",
      "semantics": "instant",
      "storage_class": "field",
      "unit": "A",
      "aggregation": "mean"
    }
  ]
}
```

> `count` 为字段总数（81）。`output_fields` 为各工位累计产出字段映射，供前端直接使用。

---

### 5.4 GET /api/ontology/impact/{device_id}

设备 / 工位故障**影响传播**：设备展开到安装工位 → 计算窗口内停机时长 → 通过 `processFlowTo+` 传递闭包求出下游受影响链（含深度）→ 估算产能损失。

**请求参数**:

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `device_id` | string | 是（路径） | - | 设备/工位 ID（EQ01、FS02...） |
| `lookback` | string | 否 | `1h` | 回溯窗口，如 `5m` / `1h` / `24h` |

**响应示例**（EQ01 故障）:

```json
{
  "source": {
    "type": "equipment",
    "device": "EQ01",
    "stations": ["FS02", "FS05", "FS07"]
  },
  "lookback": "1h",
  "affected_stations": ["FS02", "FS05", "FS07"],
  "station_downtime_min": {
    "FS02": { "downtime_min": 1.5, "sample_count": 10080 },
    "FS05": { "downtime_min": 2.58, "sample_count": 10080 },
    "FS07": { "downtime_min": 1.67, "sample_count": 10800 }
  },
  "downstream_chain": [
    { "station": "FS03", "depth": 1 },
    { "station": "FS06", "depth": 1 },
    { "station": "FS08", "depth": 1 },
    { "station": "FS04", "depth": 2 },
    { "station": "FS09", "depth": 2 },
    { "station": "FS10", "depth": 3 },
    { "station": "FS11", "depth": 4 }
  ],
  "affected_chain": ["FS02", "FS05", "FS07", "FS03", "FS06", "FS08", "FS04", "FS09", "FS10", "FS11"],
  "takt_time_s": 90,
  "lost_output_est": 3.83,
  "est": true
}
```

**字段说明**:

| 字段 | 说明 |
|------|------|
| `source.type` | `equipment`（设备，展开到安装工位）或 `station`（工位自身） |
| `source.stations` | 直接受影响工位 |
| `station_downtime_min` | 各工位停机分钟估算 = 窗口内非 RUNNING 记录占比 × 窗口分钟数 |
| `downstream_chain` | 传递闭包下游链，`depth` 为距受影响工位的跳数 |
| `affected_chain` | 受影响工位 + 下游全链（前端可直接高亮） |
| `lost_output_est` | 产能损失估算 = 总停机分钟 ÷ 节拍分钟（takt=90s → 1.5min/件），**估算值** |
| `est` | 恒为 `true`，提示前端标注「估算」 |

**请求示例**:

```bash
curl "http://localhost:8000/api/ontology/impact/FS02?lookback=1h"
curl "http://localhost:8000/api/ontology/impact/EQ01?lookback=24h"
```

**错误**: 未知设备返回 `404`（`{"detail": {"error": "未知设备: XXX"}}`）。

---

### 5.5 GET /api/ontology/graph

JSON-LD 全量图导出（前端 ECharts 图谱渲染数据源）+ 统计信息。

**请求参数**: 无

**响应示例**:

```json
{
  "stats": {
    "station": 11,
    "auxiliary": 3,
    "equipment": 5,
    "material": 6,
    "product": 4,
    "defect": 3,
    "measurement": 68,
    "total_triples": 669,
    "total_entities": 101,
    "built_at": "2026-08-06T01:55:21.308906+00:00",
    "namespaces": {
      "seat": "http://shiyu.local/seat-line/",
      "seatid": "http://shiyu.local/seat-line/id/"
    }
  },
  "graph": [ ...JSON-LD 节点/边数组... ]
}
```

> `graph` 为 JSON-LD 数组：`@id` 为实例 URI，`@type` 为类，边以属性 IRI 为键。前端遍历 `graph` 即可绘制图谱。

---

## 6. SPARQL 查询示例

### 6.1 查询所有工艺工位

```sparql
PREFIX seat: <http://shiyu.local/seat-line/>
SELECT ?st ?name WHERE {
  ?st a seat:Station ;
      seat:hasName ?name .
}
```

### 6.2 设备搭载的工位（EQ01 覆盖范围）

```sparql
PREFIX seat: <http://shiyu.local/seat-line/>
PREFIX seatid: <http://shiyu.local/seat-line/id/>
SELECT ?st WHERE { seatid:EQ01 seat:installedAt ?st }
```

### 6.3 FS02 的直接下游

```sparql
PREFIX seat: <http://shiyu.local/seat-line/>
PREFIX seatid: <http://shiyu.local/seat-line/id/>
SELECT ?next WHERE { seatid:FS02 seat:processFlowTo ?next }
```

### 6.4 FS02 的传递闭包下游（全部可达工位）

```sparql
PREFIX seat: <http://shiyu.local/seat-line/>
PREFIX seatid: <http://shiyu.local/seat-line/id/>
SELECT DISTINCT ?down WHERE { seatid:FS02 seat:processFlowTo+ ?down }
```

### 6.5 视觉检测工位及其监测字段

```sparql
PREFIX seat: <http://shiyu.local/seat-line/>
PREFIX seatid: <http://shiyu.local/seat-line/id/>
SELECT ?field ?sem WHERE {
  seatid:EQ03 seat:installedAt ?st .
  ?st seat:hasField ?field .
  ?field seat:fieldSemantics ?sem .
}
```

### 6.6 产生某类不良的工位

```sparql
PREFIX seat: <http://shiyu.local/seat-line/>
PREFIX seatid: <http://shiyu.local/seat-line/id/>
SELECT ?st WHERE { ?st seat:defectProduces seatid:ERR01 }
```

---

## 7. 错误码说明

| HTTP 状态码 | 场景 | 响应 |
|-------------|------|------|
| `200` | 查询成功 | 正常 JSON |
| `400` | SPARQL 语法错误 / 非 SELECT 语句 / 护栏拦截 | `{"detail": {"error": "仅允许 SELECT 查询..."}}` |
| `404` | 未知设备 ID（impact） | `{"detail": {"error": "未知设备: XXX"}}` |
| `502` | InfluxDB 连接失败（影响传播查询失败） | `{"detail": {"error": "..."}}` |

---

## 8. 前端集成示例（ECharts 图谱可视化）

```html
<!-- 引入 ECharts -->
<script src="https://cdn.jsdelivr.net/npm/echarts@5/dist/echarts.min.js"></script>
<div id="ontology-graph" style="width: 100%; height: 600px;"></div>

<script>
// 1) 拉取 JSON-LD 图数据
const res = await fetch('/api/ontology/graph');
const { stats, graph } = await res.json();

// 2) 展平 JSON-LD → ECharts graph 节点/边
const nodes = [], edges = [];
const seen = new Set();

graph.forEach(node => {
  const id = node['@id'];
  if (!seen.has(id)) {
    seen.add(id);
    const type = String(node['@type']).split('/').pop();
    nodes.push({
      id,
      name: id.split('/').pop(),
      category: type,              // Station / Equipment / Material ...
      symbolSize: type === 'Station' ? 50 : type === 'Equipment' ? 40 : 30,
    });
  }
  // 遍历属性，找出值为数组（对象属性多值）或字符串（单值）的边
  Object.entries(node).forEach(([pred, val]) => {
    if (pred.startsWith('@')) return;             // 跳过 @id / @type / @context
    const rel = pred.split('/').pop();
    (Array.isArray(val) ? val : [val]).forEach(v => {
      if (typeof v === 'string' && v.startsWith('http')) {
        edges.push({ source: id, target: v, label: rel });
      }
    });
  });
});

// 3) 渲染
const chart = echarts.init(document.getElementById('ontology-graph'));
chart.setOption({
  tooltip: { formatter: p => `${p.data.name}<br/>${p.data.category || ''}` },
  legend: { data: ['Station', 'Equipment', 'Material', 'Product', 'Defect', 'Auxiliary', 'MeasurementProperty'] },
  series: [{
    type: 'graph',
    layout: 'force',
    roam: true,
    draggable: true,
    data: nodes,
    links: edges,
    categories: ['Station', 'Equipment', 'Material', 'Product', 'Defect', 'Auxiliary', 'MeasurementProperty']
      .map(name => ({ name })),
    force: { repulsion: 300, edgeLength: 120 },
    label: { show: true, position: 'bottom' },
    emphasis: { focus: 'adjacency' }
  }]
});
</script>
```

### 影响传播前端提示

```javascript
// GET /api/ontology/impact/EQ01?lookback=1h
const impact = await (await fetch('/api/ontology/impact/EQ01?lookback=1h')).json();

if (impact.est) {
  console.warn('注意: lost_output_est 为估算值');
}
impact.affected_chain.forEach(st => {
  // 在图谱中高亮受影响工位（红色描边）
});
```

---

## 9. 附录：字段语义说明

字段语义（`semantics`）分为三类，定义累计 / 瞬时 / 单周期字段的读取与聚合方式：

| semantics | 含义 | 典型字段 | 前端用法 |
|-----------|------|----------|----------|
| `cumulative` | 累计值（单调递增） | `output_count` / `load_count` / `ok_count` / `ng_count` / `sequence` / `total_output_today` / `slide_rail_assy_count` / `completed_rework_count` / `pending_rework_count` / `scrap_count` / `rework_input_count` | 取最新值（`last`），用于产出/不良统计 |
| `instant` | 瞬时传感器值 | `weld_current_a` / `weld_voltage_v` / `cycle_time_s` / `robot_joint_temp_c` 等 | 窗口均值（`mean`），用于趋势图 |
| `per_cycle` | 单周期计数（非累计） | `attached_count`（4~6 件/周期）/ `spot_count` / `capture_count` / `scan_points_count` / `defect_bbox_count` | 每周期展示，**不可直接累加为产出** |

存储类别（`storage_class`）:

| storage_class | 说明 |
|---------------|------|
| `field` | InfluxDB 字段（`_field`），可参与 Flux 聚合 |
| `tag` | InfluxDB 标签列（`status` / `alarm_code` / `station_id` / `product` / `shift` 等），每条记录均携带，**不能按 `_field` 过滤** |

> 特殊说明：FS08 的 `attached_count` 是单周期装配件数（4~6），**非累计计数**，因此 FS08 的累计产出字段使用全局累计的 `sequence`（见 `output_fields`）。

---

# 第二部分 v2.0 增补：本体知识管理 API

> v2.0 在只读本体端点（v1.0）之外新增**可写管理面**（同一前缀 `/api/ontology`），
> 覆盖：实体/规则/关系增删改查、PFMEA 因果溯源、文档导入 + LLM 建模、快照重建。

## 10. 数据流总览

```mermaid
flowchart LR
    A[原始文档<br/>Rev_A_Updated_20170111.xls] -->|POST /import/documents| B[(ontology_documents<br/>uploaded)]
    B -->|POST /{doc_id}/parse| C[(draft<br/>drafted)]
    C -->|POST /{doc_id}/llm-model<br/>异步 BackgroundTasks| D[(ai_modeling<br/>ai_drafted)]
    D -->|GET /{doc_id}/model-preview<br/>人工预览| E
    E[前端确认] -->|POST /{doc_id}/confirm| F[(MySQL 五表<br/>entities/rules/relationships)]
    F -->|自动 rebuild| G[(pfmea_knowledge.json<br/>+ .jsonld 快照)]
    G -->|GET /pfmea/* + GET /graph?namespace=pfmea| H[前端 / 智能体]
```

- **存储**: MySQL 五表为主存储（`ontology_entities` / `ontology_rules` / `ontology_relationships` /
  `ontology_documents` / `ontology_import_jobs`），服务启动时幂等建表 + 存量种子导入。
- **快照**: JSON / JSON-LD 为从库重建产物（`POST /rebuild`），供只读图谱与溯源端点消费。
- **LLM 约束**: LLM 建模只写 `ai_modeling` 建议，**永不直接写库**；入库必须经人工 `confirm`。

## 11. 实体管理（/entities）

### 11.1 实体类型（entity_type 白名单）

`step`(过程步骤) / `variant`(产品变体) / `failure_mode`(失效模式) / `cause`(失效原因) /
`effect`(失效后果) / `device`(设备工位) / `defect`(缺陷码) / `parameter`(参数)

### 11.2 接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/ontology/entities?entity_type=&status=&source=&keyword=&page=&page_size=` | 分页查询 |
| GET | `/api/ontology/entities/{entity_id}` | 详情（404 不存在） |
| POST | `/api/ontology/entities` | 创建（entity_id/entity_type/name 必填；409 冲突） |
| PUT | `/api/ontology/entities/{entity_id}` | 更新（仅传入字段） |
| DELETE | `/api/ontology/entities/{entity_id}` | 删除（返回规则/关系引用清单供级联确认） |

**创建示例**:
```json
{
  "entity_id": "STP-OP010",
  "entity_type": "step",
  "name": "OP010 预装",
  "meta": {"mappedStation": "FS11"},
  "source": "manual",
  "status": "pending"
}
```

**字段说明**: `properties`/`meta` 为 JSON 对象（失效模式实体含 sev/occ/detect/rpn/class/variants；
cause 实体 meta 含 layer/layerZh；step 实体 meta 含 mappedStation；FM 实体 meta 含 mappedDefect）。

## 12. 规则管理（/rules）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/ontology/rules?step=&status=&keyword=&class=&min_rpn=&sort_by=rpn&order=desc&page=&page_size=` | 分页查询（默认 RPN 降序） |
| GET | `/api/ontology/rules/{rule_id}` | 详情 |
| POST | `/api/ontology/rules` | 创建（rule_id 必填；S/O/D 齐备时 **rpn 自动计算**） |
| PUT | `/api/ontology/rules/{rule_id}` | 更新（S/O/D 变化自动重算 RPN） |
| DELETE | `/api/ontology/rules/{rule_id}` | 删除 |

**创建示例**:
```json
{
  "rule_id": "RULE-OP130-01-02",
  "step": "OP130",
  "cause_id": "CAU-OP130-01-02",
  "cause": "焊接参数电流偏大",
  "failure_mode_id": "FM-OP130-01",
  "failure_mode": "焊点熔深不足",
  "effect": "焊点强度不足导致 disc 脱落",
  "sev": 9, "occ": 5, "detect": 6,
  "class": "SC",
  "variants": ["2nd_40IB"]
}
```

## 13. 关系管理（/relationships）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/ontology/relationships?source_id=&target_id=&predicate=&status=&page=&page_size=` | 分页查询 |
| GET | `/api/ontology/relationships/{rel_id}` | 详情 |
| POST | `/api/ontology/relationships` | 创建（source_id/target_id/predicate 必填；唯一键冲突 409） |
| PUT | `/api/ontology/relationships/{rel_id}` | 更新 |
| DELETE | `/api/ontology/relationships/{rel_id}` | 删除 |

**predicate 白名单**: `causes` / `resultsIn` / `occursAt` / `controlledBy` / `preventedBy` /
`detectedBy` / `appliesTo` / `mappedToStation` / `mappedToDefect`

**创建示例**:
```json
{
  "source_id": "FM-OP130-01",
  "predicate": "mappedToDefect",
  "target_id": "ERR01",
  "status": "confirmed"
}
```

## 14. PFMEA 因果溯源（/pfmea/*）

数据源为 `skills/ontology/data/pfmea_knowledge.json` 快照（由确认后自动重建；
也可 `POST /rebuild` 手动重建）。所有端点支持 `?variants=`（逗号分隔变体码过滤）。

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/ontology/pfmea/backward?keyword=ERR01&limit=15` | 反向溯源：现象/FM → 候选原因（缺陷码精确命中优先） |
| GET | `/api/ontology/pfmea/forward?keyword=焊接参数&limit=15` | 正向预测：原因 → 下游 FM + 后果 |
| GET | `/api/ontology/pfmea/steps/{step}?variants=` | 指定步骤失效模式清单（RPN 降序） |
| GET | `/api/ontology/pfmea/top?n=10&variants=` | RPN 最高 N 条规则 |
| GET | `/api/ontology/pfmea/layers?layer=参数层` | 按原因分层过滤规则（硬件层/参数层/工况层/运维层） |
| GET | `/api/ontology/pfmea/stats` | 知识库统计（条数 + 分层分布 + RPN TOP5） |
| GET | `/api/ontology/pfmea/steps` | 过程步骤清单 |
| GET | `/api/ontology/pfmea/variants` | 产品变体清单 |

**backward 响应示例**:
```json
{
  "kind": "backward",
  "count": 10,
  "items": [
    {
      "cause": "焊接电流偏大导致熔深超标",
      "causeId": "CAU-OP130-01-02",
      "layer": "参数层",
      "failureMode": "焊点熔深不足",
      "effect": "disc 轴脱落",
      "step": "OP130",
      "sev": 9, "occ": 5, "detect": 6, "rpn": 270,
      "class": "SC", "match": 10, "variants": ["2nd_40IB"]
    }
  ]
}
```

## 15. 文档导入 + LLM 建模（/import/*）

### 15.1 状态机

```
uploaded --parse--> drafted --llm-model--> ai_drafted --confirm--> confirmed
     \--failed(任一步失败)--> failed
```

### 15.2 接口

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/ontology/import/documents` | 上传 .xls/.xlsx（multipart `file` 字段；其他格式 400） |
| GET | `/api/ontology/import/documents?status=&page=` | 文档列表（不含 draft 大字段） |
| GET | `/api/ontology/import/documents/{doc_id}` | 详情（含 draft / ai_modeling / summary） |
| POST | `/api/ontology/import/documents/{doc_id}/parse` | 本地解析 → draft（同步） |
| POST | `/api/ontology/import/documents/{doc_id}/llm-model` | LLM 建模（**异步**，立即返回 job_id，轮询文档状态） |
| GET | `/api/ontology/import/documents/{doc_id}/model-preview` | 人工确认前预览（summary + AI 建议 + 样例） |
| POST | `/api/ontology/import/documents/{doc_id}/confirm` | 人工确认：批量入库 + 自动重建快照 |
| DELETE | `/api/ontology/import/documents/{doc_id}` | 删除文档记录与磁盘文件 |
| GET | `/api/ontology/import/jobs?doc_id=&job_type=&status=` | 导入流水线任务列表 |
| GET | `/api/ontology/import/jobs/{job_id}` | 任务详情（running/success/failed + detail） |

### 15.3 上传（curl）

```bash
curl -X POST http://localhost:8000/api/ontology/import/documents \
  -F "file=@skills/ontology/Rev_A_Updated_20170111.xls"
# → {"success": true, "doc_id": "<uuid>", "file_name": "...", "status": "uploaded"}
```

### 15.4 llm-model 异步流程

1. `POST /import/documents/{doc_id}/llm-model` → `{"job_id": "...", "status": "running"}`
2. 轮询 `GET /import/documents/{doc_id}` 直至 `status=ai_drafted`（成功）或 `failed`（失败，见 `error`）
3. `GET /import/documents/{doc_id}/model-preview` 获取 AI 建议（entityMappings /
   relationshipSuggestions / classificationFixes）供人工确认
4. 确认后 `POST /import/documents/{doc_id}/confirm` 批量入库

## 16. 快照重建 / 存量种子

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/ontology/rebuild` | 从最新 confirmed 文档重建 JSON + JSON-LD 快照 |
| POST | `/api/ontology/seed` | 从 `pfmea_knowledge.json` 幂等导入存量知识（启动时自动执行） |

## 17. v2.0 变更点（相对 v1.0）

1. **GET /graph** 新增 `?namespace=seat|pfmea|all`（默认 `seat`）：
   - `seat`：座椅产线拓扑本体（原行为）
   - `pfmea`：PFMEA 因果知识图谱（`pfmea:` 命名空间，1595 三元组）
   - `all`：两图合并（`@context` 合并 + `@graph` 拼接）
2. **GET /schema** 响应新增 `pfmea` 键：PFMEA 词汇表（命名空间/类/属性/实体类型/原因分层/缺陷码）。
3. 新表 `ontology_*` 五张，由服务启动钩子幂等创建（数据库未就绪时静默跳过）。

## 18. 错误码（v2.0 管理面）

| 状态码 | 场景 | 响应体 |
|--------|------|--------|
| 400 | 参数非法：entity_type/predicate/status 不在白名单、文档格式不支持、未 parse 就 llm-model | `{"detail": "..."}` |
| 404 | 实体/规则/关系/文档/任务不存在 | `{"detail": "实体 xxx 不存在"}` |
| 409 | 唯一键冲突：entity_id / rule_id / (source_id,target_id,predicate) 重复 | `{"detail": "实体 ID 已存在: xxx"}` |
| 500 | 解析/LLM/入库异常 | `{"detail": "解析失败: ..."}` |
