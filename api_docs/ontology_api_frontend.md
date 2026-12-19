# 本体层（Ontology）API 前端集成指南

> **版本**: v1.0  
> **更新日期**: 2026-08-06  
> **Base URL**: `http://<host>:8000`  
> **API Prefix**: `/api/ontology`  
> **面向对象**: 前端工程师 / 大屏开发 / 报表开发 / 智能体集成  
> **配套文档**: `ontology_api.md`（接口定义全量版）、`seat_line_api.md`（结构/时序查询）、`quality_api_frontend.md`（质量指标）

---

## 目录

1. [本体层定位：和 /api/seat 的分工](#1-本体层定位和-apiseat-的分工)
2. [通用说明](#2-通用说明)
3. [接口总览](#3-接口总览)
4. [核心业务场景与推荐接口](#4-核心业务场景与推荐接口)
5. [场景一：工艺图谱大屏（/graph）](#5-场景一工艺图谱大屏graph)
6. [场景二：故障影响分析（/impact）](#6-场景二故障影响分析impact)
7. [场景三：字段语义驱动报表（/fields /schema）](#7-场景三字段语义驱动报表fields-schema)
8. [场景四：全局语义搜索（/query）](#8-场景四全局语义搜索query)
9. [场景五：图谱图例与类型筛选（/schema）](#9-场景五图谱图例与类型筛选schema)
10. [前端联动架构总览](#10-前端联动架构总览)
11. [附录：完整测试样例集（curl）](#11-附录完整测试样例集curl)
12. [附录：字段语义速查](#12-附录字段语义速查)

---

## 1. 本体层定位：和 /api/seat 的分工

**核心原则**：`/api/seat` 回答"**数据是什么**"，`/api/ontology` 回答"**关系是什么、影响是什么**"。两者共享同一份 `seat_line_topology.json` 事实源，前端常组合使用。

```mermaid
flowchart TB
    subgraph 结构层 /api/seat/*
        S1["FS02 有哪些字段？<br/>FS02 上下游是谁？<br/>FS02 最近1小时产出/不良/OEE？"]
    end
    subgraph 本体层 /api/ontology/*
        O1["EQ01 覆盖哪些工位？<br/>FS02 故障会影响哪些下游？<br/>字段是累计还是瞬时？<br/>哪些工位产生 ERR01 缺陷？"]
    end
    S1 --> 前端
    O1 --> 前端
```

| 对比项 | `/api/seat/*` | `/api/ontology/*` |
|--------|--------------|-------------------|
| 查询方式 | 直接结构遍历 + InfluxDB 时序 | SPARQL 图推理 + 影响传播估算 |
| 典型回答 | "数据是什么" | "关系是什么、影响是什么" |
| 前端用途 | 看板数字、趋势图、表格 | 图谱、影响分析、语义搜索、字段字典 |
| 典型端点 | `/devices/{id}/stats`、`/devices/{id}/data` | `/graph`、`/impact/{id}`、`/fields` |

> 💡 前端不必纠结选哪套——**看板的数字来自 seat，关系与影响来自 ontology，质量指标来自 quality**，三套接口按需组合。

---

## 2. 通用说明

### 2.1 请求格式

- 全部为 `GET` 请求，参数走 URL（`query` 参数用 `--data-urlencode` 编码）
- 响应均为 `application/json`，UTF-8

### 2.2 认证方式

- 与其它接口一致，如启用鉴权请携带 `Authorization: Bearer <token>`
- 本体路由未强制鉴权，由网关统一控制

### 2.3 响应格式

- **列表/字典接口**：直接返回 JSON 对象
- **SPARQL 查询**：`{vars, rows, count}`，每行值为 `{type, value, lang?, datatype?}`
- **错误**：`400` SPARQL 语法错误 / 非 SELECT；`404` 未知设备；`502` InfluxDB 失败

### 2.4 估算标记

`/impact/{device_id}` 返回的 `lost_output_est` 是**估算值**，响应中 `est: true`，**前端必须在 UI 上标注「估算」**，避免业务误判为精确计数。

### 2.5 命名空间与实例 URI

| 前缀 | IRI | 用途 |
|------|-----|------|
| `seat` | `http://shiyu.local/seat-line/` | 类与属性 |
| `seatid` | `http://shiyu.local/seat-line/id/` | 实例（如 `seatid:FS02`） |

前端从 URI 取短名：`id.split('/').pop()` → `FS02`、`EQ01`。

---

## 3. 接口总览

| 方法 | 路径 | 用途 | 前端场景 |
|------|------|------|----------|
| GET | `/api/ontology/schema` | 本体词汇（命名空间/类/属性/字段语义） | 图例、类型筛选、动态表单 |
| GET | `/api/ontology/query?q=<sparql>&limit=` | 执行 SPARQL 查询（SELECT-only） | 全局语义搜索 / AI 问答 |
| GET | `/api/ontology/fields` | 全部字段语义字典（81 字段） | 报表自动选聚合方式/单位 |
| GET | `/api/ontology/impact/{device_id}?lookback=` | 设备故障影响传播 + 产能损失估算 | 告警联动影响分析 |
| GET | `/api/ontology/graph` | JSON-LD 全量图导出 | 工艺图谱大屏 |

---

## 4. 核心业务场景与推荐接口

| 优先级 | 场景 | 组合接口 | 价值 |
|--------|------|---------|------|
| ⭐⭐⭐ | **故障影响分析**：告警 → 高亮受影响工位 + 损失估算 | `impact` + `seat/devices/{id}/stats` | 排产决策、停线定损 |
| ⭐⭐⭐ | **工艺图谱大屏**：数字孪生浏览 | `graph` + `schema` | 直观展示产线全貌 |
| ⭐⭐ | **字段语义驱动报表**：动态生成统计/趋势图 | `fields` + `schema` | 消除硬编码，自动适配新设备 |
| ⭐⭐ | **语义搜索**：全局搜索框 / AI 助手问答 | `query` | 快速定位设备、缺陷、关系 |
| ⭐ | **设备覆盖范围**：点设备看其搭载的工位 | `query` / `impact.source.stations` | 设备台账 |

---

## 5. 场景一：工艺图谱大屏（/graph）

### 5.1 接口

`GET /api/ontology/graph`

**响应**：`{stats: {...}, graph: [...]}`。`graph` 为 JSON-LD 数组，每节点含 `@id`（实例 URI）、`@type`（类）、以属性 IRI 为键的边。

```json
{
  "stats": {
    "station": 11, "auxiliary": 3, "equipment": 5,
    "material": 6, "product": 4, "defect": 3,
    "measurement": 68, "total_triples": 669, "total_entities": 101
  },
  "graph": [
    {
      "@id": "http://shiyu.local/seat-line/id/FS02",
      "@type": "http://shiyu.local/seat-line/Station",
      "http://shiyu.local/seat-line/hasName": "坐垫机器人焊接工作站",
      "http://shiyu.local/seat-line/processFlowTo": ["http://shiyu.local/seat-line/id/FS03", "..."],
      "http://shiyu.local/seat-line/installedAt": {"@id": "http://shiyu.local/seat-line/id/EQ01"},
      "http://shiyu.local/seat-line/taktTime": 90.0
    }
  ]
}
```

### 5.2 前端联动

**Step 1：展平 JSON-LD → ECharts graph 节点/边**

```javascript
async function loadOntologyGraph(chart) {
  const { stats, graph } = await (await fetch('/api/ontology/graph')).json();

  const nodes = [], edges = [], seen = new Set();
  graph.forEach(node => {
    const id = node['@id'];
    if (!seen.has(id)) {
      seen.add(id);
      const type = String(node['@type']).split('/').pop();   // Station/Equipment/...
      nodes.push({
        id,
        name: id.split('/').pop(),
        category: type,
        symbolSize: type === 'Station' ? 50 : type === 'Equipment' ? 40 : 30,
      });
    }
    Object.entries(node).forEach(([pred, val]) => {
      if (pred.startsWith('@')) return;                       // 跳过 @id/@type/@context
      const rel = pred.split('/').pop();
      (Array.isArray(val) ? val : [val]).forEach(v => {
        if (typeof v === 'string' && v.startsWith('http')) {
          edges.push({ source: id, target: v, label: rel });
        } else if (v && typeof v === 'object' && v['@id']) {
          edges.push({ source: id, target: v['@id'], label: rel });
        }
      });
    });
  });

  chart.setOption({
    tooltip: { formatter: p => `${p.data.name}<br/>${p.data.category || ''}` },
    legend: { data: ['Station', 'Equipment', 'Material', 'Product', 'Defect', 'Auxiliary', 'MeasurementProperty'] },
    series: [{
      type: 'graph', layout: 'force', roam: true, draggable: true,
      data: nodes, links: edges,
      categories: ['Station', 'Equipment', 'Material', 'Product', 'Defect', 'Auxiliary', 'MeasurementProperty'].map(name => ({ name })),
      force: { repulsion: 300, edgeLength: 120 },
      label: { show: true, position: 'bottom' },
      emphasis: { focus: 'adjacency' }
    }]
  });
  return { chart, nodes, edges };
}
```

**Step 2：点击节点 → 联动详情**

```javascript
chart.on('click', params => {
  const id = params.data.id.split('/').pop();       // 如 FS02 / EQ01
  // 跳设备详情页（用 /api/seat 看实时数据）
  location.href = `/device-detail?device=${id}`;
  // 或弹窗同时拉取质量报告
  // fetch(`/api/quality/report/${id}/${metricField}`)
});
```

---

## 6. 场景二：故障影响分析（/impact）

### 6.1 接口

`GET /api/ontology/impact/{device_id}?lookback=1h`

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `device_id` | string | ✅（路径） | - | 设备/工位 ID（EQ01、FS02...） |
| `lookback` | string | ❌ | `1h` | 回溯窗口：`5m` / `1h` / `24h` |

**响应**（EQ01 故障示例）：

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

### 6.2 前端联动

**Step 1：告警 → 影响分析弹窗**

```javascript
// 告警中心点击"查看影响范围"
async function showImpact(deviceId, lookback = '1h') {
  const impact = await (await fetch(`/api/ontology/impact/${deviceId}?lookback=${lookback}`)).json();

  // ① 受影响工位列表 + 停机时长
  renderTable(Object.entries(impact.station_downtime_min).map(([st, v]) => ({
    station: st, downtime: v.downtime_min.toFixed(2) + ' min', samples: v.sample_count,
  })));

  // ② 下游链展示（depth 越深影响越间接）
  const chain = impact.downstream_chain
    .map(d => `${d.station}(${'↳'.repeat(d.depth)})`).join(' ');
  document.getElementById('chain').textContent = chain;

  // ③ 损失估算卡片（必须标注"估算"）
  document.getElementById('loss').innerHTML = impact.est
    ? `预计损失 <b>${impact.lost_output_est}</b> 件 <span class="est-badge">估算</span>`
    : `损失 ${impact.lost_output_est} 件`;
}
```

**Step 2：图谱高亮受影响链**

```javascript
// 复用场景一加载的 chart，传入 affected_chain 高亮
function highlightAffected(chart, nodeMap, affectedChain) {
  chart.setOption({
    series: [{
      data: affectedChain.map(st => {
        const n = nodeMap.get(st);
        return n ? { ...n, itemStyle: { color: '#F56C6C', borderWidth: 3 } } : null;
      }).filter(Boolean),
    }],
  });
}
```

**Step 3（进阶）：损失金额估算**

```javascript
// impact.lost_output_est（件）× 单件价值（前端配置）= 经济损失
// 同时可调 /api/seat/devices/{id}/stats?lookback=1h 拿实时产出做对比
const lossCost = impact.lost_output_est * PART_COST[productType]; // 元
```

> ⚠️ 注意：`impact` 目前基于**焊装线**本体图（FS/EQ 系列）。装配线 ST 系列暂不支持，前端需先判断设备所属产线。

---

## 7. 场景三：字段语义驱动报表（/fields /schema）

### 7.1 接口

`GET /api/ontology/fields`

**响应**（节选）：

```json
{
  "count": 81,
  "output_fields": {
    "FS01": "load_count", "FS02": "output_count",
    "FS03": "ok_count", "FS08": "sequence", ...
  },
  "fields": [
    { "field": "output_count", "semantics": "cumulative", "storage_class": "field", "unit": "件", "aggregation": "last" },
    { "field": "weld_current_a", "semantics": "instant", "storage_class": "field", "unit": "A", "aggregation": "mean" }
  ]
}
```

### 7.2 前端联动：动态报表生成器

```javascript
// ① 启动时拉取字段字典，构建"指标选择器"
const dict = await (await fetch('/api/ontology/fields')).json();
const fieldMap = Object.fromEntries(dict.fields.map(f => [f.field, f]));

// ② 选择设备后，自动带出该设备的累计产出字段
const deviceField = dict.output_fields[deviceId];   // FS02 → output_count

// ③ 报表配置由语义字典驱动，不再硬编码
function buildChartOption(deviceId, field) {
  const meta = fieldMap[field];
  return {
    title: { text: `${deviceId} - ${field}` },
    unit: meta?.unit,                                // Y 轴单位
    aggregation: meta?.aggregation,                  // last / mean
    semantics: meta?.semantics,                      // cumulative / instant / per_cycle
  };
}

// ④ 下拉框选项自动生成
const options = dict.fields
  .filter(f => f.semantics === 'instant' || f.semantics === 'cumulative')
  .map(f => `<option value="${f.field}">${f.field}（${f.unit}）</option>`);
```

### 7.3 字段语义前端处理规则

| semantics | 含义 | 前端用法 |
|-----------|------|----------|
| `cumulative` | 累计值（单调递增） | 取最新值（`last`），用于产出/不良统计，差值计算产量 |
| `instant` | 瞬时传感器值 | 窗口均值（`mean`），用于趋势图 |
| `per_cycle` | 单周期计数（非累计） | 每周期展示，**不可直接累加为产出** |

> ⚠️ **关键业务坑**：FS08 的 `attached_count` 是单周期装配件数（4~6 件），**非累计**，FS08 的累计产出应使用 `sequence`（已在 `output_fields` 中正确映射）。前端若用语义字典驱动统计，可自动避开此类错误。

---

## 8. 场景四：全局语义搜索（/query）

### 8.1 接口

`GET /api/ontology/query?q=<sparql>&limit=100`

| 参数 | 类型 | 必填 | 默认 | 说明 |
|------|------|------|------|------|
| `q` | string | ✅ | - | SPARQL SELECT 语句 |
| `limit` | int | ❌ | 100 | 结果行数上限（1~500） |

**护栏**：仅允许 `SELECT`；`INSERT/DELETE/CONSTRUCT/DESCRIBE/ASK/UPDATE` 一律拒绝（400）。未写 `LIMIT` 自动注入。

**响应**：

```json
{
  "vars": ["st"],
  "rows": [
    { "st": { "type": "uri", "value": "http://shiyu.local/seat-line/id/FS02" } },
    { "st": { "type": "uri", "value": "http://shiyu.local/seat-line/id/FS05" } }
  ],
  "count": 2
}
```

### 8.2 前端联动：搜索框 + SPARQL 模板映射

```javascript
// 预置语义模板（前端配置），把关键词映射为 SPARQL
const SPARQL_TEMPLATES = {
  '所有工位': `PREFIX seat: <http://shiyu.local/seat-line/>
    SELECT ?st ?name WHERE { ?st a seat:Station ; seat:hasName ?name }`,
  '设备搭载工位': (eq) => `PREFIX seat: <http://shiyu.local/seat-line/>
    PREFIX seatid: <http://shiyu.local/seat-line/id/>
    SELECT ?st WHERE { seatid:${eq} seat:installedAt ?st }`,
  '直接下游': (st) => `PREFIX seat: <http://shiyu.local/seat-line/>
    PREFIX seatid: <http://shiyu.local/seat-line/id/>
    SELECT ?next WHERE { seatid:${st} seat:processFlowTo ?next }`,
  '传递闭包下游': (st) => `PREFIX seat: <http://shiyu.local/seat-line/>
    PREFIX seatid: <http://shiyu.local/seat-line/id/>
    SELECT DISTINCT ?down WHERE { seatid:${st} seat:processFlowTo+ ?down }`,
  '产生某缺陷的工位': (defect) => `PREFIX seat: <http://shiyu.local/seat-line/>
    PREFIX seatid: <http://shiyu.local/seat-line/id/>
    SELECT ?st WHERE { ?st seat:defectProduces seatid:${defect} }`,
};

// 关键词 → 匹配模板 → 执行
async function semanticSearch(keyword) {
  let sparql;
  const m = keyword.match(/^(.*)的(下游|上游|设备|工位)$/);   // 简单意图解析
  if (m) {
    sparql = SPARQL_TEMPLATES['直接下游'](m[1].toUpperCase());
  } else {
    sparql = SPARQL_TEMPLATES['所有工位'];
  }
  const q = encodeURIComponent(sparql);
  const res = await fetch(`/api/ontology/query?q=${q}`).then(r => r.json());
  // rows 的 value 是完整 URI，取短名展示
  return res.rows.map(r => Object.fromEntries(
    Object.entries(r).map(([k, v]) => [k, v.value.split('/').pop()])
  ));
}
```

---

## 9. 场景五：图谱图例与类型筛选（/schema）

### 9.1 接口

`GET /api/ontology/schema`

**响应**（节选）：

```json
{
  "namespaces": { "seat": "http://shiyu.local/seat-line/", "seatid": "http://shiyu.local/seat-line/id/" },
  "classes": {
    "station": "http://shiyu.local/seat-line/Station",
    "auxiliary": "http://shiyu.local/seat-line/Auxiliary",
    "equipment": "http://shiyu.local/seat-line/Equipment",
    "material": "http://shiyu.local/seat-line/Material",
    "product": "http://shiyu.local/seat-line/Product",
    "defect": "http://shiyu.local/seat-line/Defect",
    "measurement": "http://shiyu.local/seat-line/MeasurementProperty"
  },
  "edge_labels": {
    "process_flow": "工艺流转", "installed_at": "搭载设备", "supplies": "供给物料",
    "material_input": "投入工位", "produces": "产出", "defect_flow": "检出不良输送至",
    "defect_produces": "产生不良品类型", "rework_return": "返修合格后回流至", "has_field": "监测字段"
  },
  "meta": { "takt_time_s": 90, "line_name": "汽车座椅焊装线", "version": "1.0" }
}
```

### 9.2 前端联动

```javascript
// ① 图例、节点类型筛选器、边类型筛选器全部动态生成
const schema = await (await fetch('/api/ontology/schema')).json();

const typeFilter = Object.entries(schema.classes)
  .map(([k, iri]) => `<label><input type="checkbox" value="${k}" checked> ${k}</label>`)
  .join('');
document.getElementById('type-filter').innerHTML = typeFilter;

// ② 边悬停提示用中文标签
const labelOf = pred => schema.edge_labels[pred] || pred;
// 在 ECharts tooltip formatter 中使用 labelOf(edge.label)

// ③ 展示产线元信息（节拍等）
document.getElementById('meta').textContent =
  `${schema.meta.line_name} · 节拍 ${schema.meta.takt_time_s}s`;
```

---

## 10. 前端联动架构总览

```mermaid
flowchart LR
    A[告警中心<br/>阈值/SPC 告警] -->|点击设备| B{是否需影响分析?}
    B -->|是| C["/api/ontology/impact/{dev}<br/>受影响链+损失估算"]
    B -->|否| D["/api/seat/devices/{dev}<br/>实时数据"]
    C --> E[图谱大屏高亮 affected_chain]
    D --> F[质量报告/趋势图<br/>/api/quality/*]
    G[工艺图谱大屏<br/>/api/ontology/graph] -->|点击节点| D
    H[报表生成器<br/>/api/ontology/fields] -->|语义字典| I[自动选择聚合方式/单位]
    J[全局搜索框<br/>/api/ontology/query] -->|SPARQL 模板| K[结果列表/小图谱]
```

---

## 11. 附录：完整测试样例集（curl）

> 假设服务运行在 `127.0.0.1:8000`。`python -m json.tool` 仅用于格式化输出。

### 11.1 图谱与模式

```bash
# ① 全量图导出（图谱大屏数据源）
curl -s "http://127.0.0.1:8000/api/ontology/graph" | python -m json.tool

# ② 本体模式（图例/筛选器/元信息）
curl -s "http://127.0.0.1:8000/api/ontology/schema" | python -m json.tool

# ③ 字段语义字典（报表生成器）
curl -s "http://127.0.0.1:8000/api/ontology/fields" | python -m json.tool
```

### 11.2 影响传播

```bash
# ④ 工位故障影响（默认 1h）
curl -s "http://127.0.0.1:8000/api/ontology/impact/FS02?lookback=1h" | python -m json.tool

# ⑤ 设备故障影响（24h）
curl -s "http://127.0.0.1:8000/api/ontology/impact/EQ01?lookback=24h" | python -m json.tool

# ⑥ 未知设备 → 404
curl -s -w "\nHTTP %{http_code}\n" "http://127.0.0.1:8000/api/ontology/impact/XX99"
```

### 11.3 SPARQL 查询

```bash
# ⑦ 所有工艺工位
curl -G "http://127.0.0.1:8000/api/ontology/query" \
  --data-urlencode "q=PREFIX seat: <http://shiyu.local/seat-line/> SELECT ?st ?name WHERE { ?st a seat:Station ; seat:hasName ?name }" | python -m json.tool

# ⑧ 设备搭载工位（EQ01 覆盖范围）
curl -G "http://127.0.0.1:8000/api/ontology/query" \
  --data-urlencode "q=PREFIX seat: <http://shiyu.local/seat-line/> PREFIX seatid: <http://shiyu.local/seat-line/id/> SELECT ?st WHERE { seatid:EQ01 seat:installedAt ?st }" | python -m json.tool

# ⑨ FS02 直接下游
curl -G "http://127.0.0.1:8000/api/ontology/query" \
  --data-urlencode "q=PREFIX seat: <http://shiyu.local/seat-line/> PREFIX seatid: <http://shiyu.local/seat-line/id/> SELECT ?next WHERE { seatid:FS02 seat:processFlowTo ?next }" | python -m json.tool

# ⑩ FS02 传递闭包下游（全部可达）
curl -G "http://127.0.0.1:8000/api/ontology/query" \
  --data-urlencode "q=PREFIX seat: <http://shiyu.local/seat-line/> PREFIX seatid: <http://shiyu.local/seat-line/id/> SELECT DISTINCT ?down WHERE { seatid:FS02 seat:processFlowTo+ ?down }" | python -m json.tool

# ⑪ 视觉检测工位及其监测字段
curl -G "http://127.0.0.1:8000/api/ontology/query" \
  --data-urlencode "q=PREFIX seat: <http://shiyu.local/seat-line/> PREFIX seatid: <http://shiyu.local/seat-line/id/> SELECT ?field ?sem WHERE { seatid:EQ03 seat:installedAt ?st . ?st seat:hasField ?field . ?field seat:fieldSemantics ?sem }" | python -m json.tool

# ⑫ 产生焊点缺陷的工位
curl -G "http://127.0.0.1:8000/api/ontology/query" \
  --data-urlencode "q=PREFIX seat: <http://shiyu.local/seat-line/> PREFIX seatid: <http://shiyu.local/seat-line/id/> SELECT ?st WHERE { ?st seat:defectProduces seatid:ERR01 }" | python -m json.tool

# ⑬ 非 SELECT 语句被护栏拒绝 → 400
curl -s -w "\nHTTP %{http_code}\n" -G "http://127.0.0.1:8000/api/ontology/query" \
  --data-urlencode "q=DELETE WHERE { ?s ?p ?o }"
```

### 11.4 与 seat/quality 组合联动

```bash
# ⑭ 告警设备 → 影响分析 → 实时统计 三连查（FS02）
curl -s "http://127.0.0.1:8000/api/ontology/impact/FS02?lookback=1h" | python -m json.tool
curl -s "http://127.0.0.1:8000/api/seat/devices/FS02/stats?lookback=1h" | python -m json.tool
curl -s "http://127.0.0.1:8000/api/quality/report/FS02/weld_current_a" | python -m json.tool
```

---

## 12. 附录：字段语义速查

| semantics | 含义 | 典型字段 | 前端用法 |
|-----------|------|----------|----------|
| `cumulative` | 累计值（单调递增） | `output_count` / `load_count` / `ok_count` / `ng_count` / `sequence` / `total_output_today` / `slide_rail_assy_count` / `completed_rework_count` / `pending_rework_count` / `scrap_count` / `rework_input_count` | 取最新值（`last`），差值算产量 |
| `instant` | 瞬时传感器值 | `weld_current_a` / `weld_voltage_v` / `cycle_time_s` / `robot_joint_temp_c` 等 | 窗口均值（`mean`），趋势图 |
| `per_cycle` | 单周期计数（非累计） | `attached_count`（4~6 件/周期）/ `spot_count` / `capture_count` / `scan_points_count` / `defect_bbox_count` | 每周期展示，**不可累加为产出** |

**存储类别**（`storage_class`）：

| storage_class | 说明 | 前端注意 |
|---------------|------|----------|
| `field` | InfluxDB 字段（`_field`） | 可参与 Flux 聚合，直接查询 |
| `tag` | InfluxDB 标签列（`status` / `alarm_code` / `station_id` / `product` / `shift`） | **不能按 `_field` 过滤**，查询时注意 |

**各工位累计产出字段映射**（`output_fields`，取最新值即可算产出）：

| 工位 | 产出字段 | 工位 | 产出字段 |
|------|----------|------|----------|
| FS01 | `load_count` | FS08 | `sequence`（全局累计） |
| FS02 | `output_count` | FS09 | `ok_count` |
| FS03 | `ok_count` | FS10 | `ok_count` |
| FS04 | `load_count` | FS11 | `total_output_today` |
| FS05 | `output_count` | A01 | `slide_rail_assy_count` |
| FS06 | `output_count` | A02 | `completed_rework_count` |
| FS07 | `output_count` | | |

---

## 附：常见问题

**Q1：前端该用 `/api/seat` 还是 `/api/ontology`？**
A：两者不冲突。看板数字/趋势/表格用 seat（数据），关系/影响/语义用 ontology（知识），质量用 quality（指标）。组合使用效果最佳。

**Q2：`lost_output_est` 能当精确值用吗？**
A：不能。它是估算值（`est: true`），基于窗口内非 RUNNING 记录占比 × 节拍推算，UI 必须标注「估算」。

**Q3：装配线（ST 系列）设备能查影响分析吗？**
A：暂不支持。`/impact` 基于焊装线本体图（FS/EQ 系列）。装配线设备请先确认产线归属，避免误用。

**Q4：SPARQL 查询写错了会怎样？**
A：返回 `400`，响应 `{"detail": {"error": "..."}}` 含具体原因。仅支持 SELECT 语句，前端模板可预先校验。

---

# 第二部分 v2.0 增补：PFMEA 知识管理页面

> v2.0 新增**可写管理面**（同一前缀 `/api/ontology`）。面向前端新增三类页面：
> ① 知识库表格管理（实体/规则/关系 CRUD）；② 文档导入向导（上传→解析→LLM 建模→预览→确认）；
> ③ PFMEA 因果溯源查询框。前端可复用既有 axios 封装，`baseURL` 不变。

## 场景八：知识库管理页（实体 / 规则 / 关系表格）

**推荐接口**：

| 目的 | 接口 |
|------|------|
| 实体列表（可按类型/状态/关键字过滤） | `GET /api/ontology/entities?entity_type=&status=&keyword=&page=&page_size=` |
| 实体新建/编辑/删除 | `POST/PUT/DELETE /api/ontology/entities/{entity_id}` |
| 规则列表（默认 RPN 降序，可升序/按列排序） | `GET /api/ontology/rules?sort_by=rpn&order=desc&min_rpn=&class=` |
| 规则新建/编辑/删除 | `POST/PUT/DELETE /api/ontology/rules/{rule_id}` |
| 关系列表（按 predicate 过滤） | `GET /api/ontology/relationships?predicate=causes&page=&page_size=` |
| 关系新建/编辑/删除 | `POST/PUT/DELETE /api/ontology/relationships/{rel_id}` |

**分页约定**：所有列表返回 `{"items": [...], "total": N, "page": p, "page_size": s}`。

**UI 要点**：
- 实体类型用下拉选择（step/variant/failure_mode/cause/effect/device/defect/parameter）；
- 规则表格默认按 RPN 降序展示，RPN 列支持排序切换；
- 删除实体前，后端会返回引用它的规则/关系清单，前端应弹确认框提示「删除将影响 N 条规则 / M 条关系」；
- `properties`/`meta`/`variants` 为 JSON 字段，编辑用 JSON 编辑器（或展开为键值对表单）。

**curl 冒烟**：
```bash
curl "http://localhost:8000/api/ontology/entities?page_size=5"
curl "http://localhost:8000/api/ontology/rules?sort_by=rpn&order=desc&page_size=5"
curl "http://localhost:8000/api/ontology/relationships?predicate=occursAt&page_size=5"
curl -X POST http://localhost:8000/api/ontology/entities \
  -H "Content-Type: application/json" \
  -d '{"entity_id":"STP-OP010","entity_type":"step","name":"OP010 预装","status":"pending"}'
```

## 场景九：PFMEA 溯源查询框（根因分析）

**推荐接口**：

| 用途 | 接口 | 示例 |
|------|------|------|
| 反向溯源（现象/缺陷码→原因） | `GET /pfmea/backward?keyword=ERR01` | 输入报警码/失效现象 |
| 正向预测（原因→后果） | `GET /pfmea/forward?keyword=焊接参数` | 输入参数/原因关键词 |
| 指定步骤失效清单 | `GET /pfmea/steps/OP130` | 步骤维度下拉 |
| RPN 高优风险 | `GET /pfmea/top?n=10` | 质量大屏 Top 风险 |
| 原因分层过滤 | `GET /pfmea/layers?layer=参数层` | 参数层/硬件层/工况层/运维层 |
| 变体过滤 | 任意端点加 `&variants=2nd_40IB` | 逗号分隔多值 |

**UI 要点**：
- backward 结果按 `match` 分数降序，缺陷码（ERR01 等）精确命中排最前；
- 每条结果展示 cause / step / layer / rpn / class / variants，点击可跳转到规则详情；
- 空结果时提示「知识库中无匹配，请先确认导入文档或调整关键词」。

**curl 冒烟**：
```bash
curl "http://localhost:8000/api/ontology/pfmea/backward?keyword=ERR01"
curl "http://localhost:8000/api/ontology/pfmea/forward?keyword=焊接参数"
curl "http://localhost:8000/api/ontology/pfmea/stats"
curl "http://localhost:8000/api/ontology/pfmea/top?n=5"
```

## 场景十：文档导入向导（上传→解析→LLM 建模→预览→确认）

**流程（对应前端 5 步向导）**：

```mermaid
flowchart LR
    S1[① 上传 xls/xlsx] --> S2[② 解析为 draft]
    S2 --> S3[③ LLM 建模建议<br/>异步轮询]
    S3 --> S4[④ 预览 AI 建议]
    S4 --> S5[⑤ 人工确认入库]
```

| 步骤 | 接口 | 说明 |
|------|------|------|
| ① 上传 | `POST /import/documents`（`FormData`，字段名 `file`） | 仅 .xls/.xlsx，返回 doc_id |
| ② 解析 | `POST /import/documents/{doc_id}/parse` | 同步；成功 status=drafted |
| ③ LLM 建模 | `POST /import/documents/{doc_id}/llm-model` | **异步**，立即返回 `{"job_id":..., "status":"running"}` |
| ③ 轮询 | `GET /import/documents/{doc_id}` | 轮询至 status=ai_drafted/failed |
| ④ 预览 | `GET /import/documents/{doc_id}/model-preview` | summary + entityMappings/relationshipSuggestions/classificationFixes |
| ⑤ 确认 | `POST /import/documents/{doc_id}/confirm` | 批量入库 + 自动重建快照 |

**UI 要点**：
- 上传后用进度条占位，步骤 ② 同步等待，步骤 ③ 展示「AI 建模中…」并每 3~5s 轮询文档状态；
- 预览页将 AI 建议分为三类卡片（实体映射 / 关系建议 / 分类修正），每条含 reason，可勾选采纳（前端仅作展示，**后端确认时默认不自动应用 AI 建议**）；
- 确认成功后提示「已入库并重建知识图谱」，可跳转场景九溯源页验证 ERR01 查询。

**curl 冒烟（全链路）**：
```bash
# ① 上传
curl -X POST http://localhost:8000/api/ontology/import/documents \
  -F "file=@skills/ontology/Rev_A_Updated_20170111.xls"
# ② 解析（替换为返回的 doc_id）
curl -X POST http://localhost:8000/api/ontology/import/documents/<doc_id>/parse
# ③ LLM 建模（异步）
curl -X POST http://localhost:8000/api/ontology/import/documents/<doc_id>/llm-model
# ④ 轮询文档状态直至 ai_drafted / failed
curl http://localhost:8000/api/ontology/import/documents/<doc_id>
# ⑤ 预览
curl http://localhost:8000/api/ontology/import/documents/<doc_id>/model-preview
# ⑥ 确认入库
curl -X POST http://localhost:8000/api/ontology/import/documents/<doc_id>/confirm
# ⑦ 验证图谱合并
curl "http://localhost:8000/api/ontology/graph?namespace=all"
```

## 场景十一：图谱/词汇表扩展（v2.0 变更）

- **图谱**：`GET /graph` 新增 `?namespace=seat|pfmea|all`（默认 seat 保持向后兼容）。
  前端大屏可在「产线拓扑」与「PFMEA 因果」两个视图间切换，或合并展示；
- **词汇表**：`GET /schema` 响应新增 `pfmea` 键，含命名空间 `pfmea`/`pfmeaid`、
  类（ProcessStep/FailureMode/FailureCause/FailureEffect/ProductVariant/ControlCharacteristic/Device/Defect）、
  9 个对象属性、原因分层（硬件层/参数层/工况层/运维层）、缺陷码（ERR01/02/03）。

```bash
curl "http://localhost:8000/api/ontology/schema"        # 查看 seat + pfmea 词汇
curl "http://localhost:8000/api/ontology/graph?namespace=pfmea"
curl "http://localhost:8000/api/ontology/graph?namespace=all"
```

## 附录：v2.0 新增接口速查

| 分组 | 端点 |
|------|------|
| 实体 | `GET/POST /entities`、`GET/PUT/DELETE /entities/{entity_id}` |
| 规则 | `GET/POST /rules`、`GET/PUT/DELETE /rules/{rule_id}` |
| 关系 | `GET/POST /relationships`、`GET/PUT/DELETE /relationships/{rel_id}` |
| PFMEA 溯源 | `GET /pfmea/backward`、`/pfmea/forward`、`/pfmea/steps/{step}`、`/pfmea/top`、`/pfmea/layers`、`/pfmea/stats`、`/pfmea/steps`、`/pfmea/variants` |
| 导入 | `POST /import/documents`、`GET /import/documents`、`GET /import/documents/{doc_id}`、`POST .../parse`、`POST .../llm-model`、`GET .../model-preview`、`POST .../confirm`、`DELETE .../documents/{doc_id}`、`GET /import/jobs`、`GET /import/jobs/{job_id}` |
| 维护 | `POST /rebuild`、`POST /seed` |
