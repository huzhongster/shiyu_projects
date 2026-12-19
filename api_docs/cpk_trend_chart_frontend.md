# CPK 趋势曲线图 — 前端 ECharts 对接规格（含 1.67 Gap 呈现）

> **版本**: v1.0
> **更新日期**: 2026-08-07
> **面向对象**: 前端工程师 / 大屏开发
> **后端接口**: `GET /api/quality/capability/trend/{device_id}/{metric_field}`（已扩展）
> **配套文档**: `quality_api_frontend.md`（质量指标全量接口）

---

## 1. 目标

针对**单个「设备 + 参数」**绘制 CPK 历史趋势曲线图，直观呈现：

1. CPK 随时间的变化趋势（上升 / 下降 / 平稳）
2. 与**安全件阈值 1.67**（IATF16949，座椅骨架/滑轨类安全件强制要求）的差距（gap）
3. 低于 1.67 的危险区间与当前达标状态

采用 ECharts 交互折线图：可缩放（dataZoom）、悬停显示 tooltip、点击点位查看明细。

---

## 2. 接口契约（已扩展）

```
GET /api/quality/capability/trend/{device_id}/{metric_field}
    ?index_type=CPK        # CPK | CMK，默认 CPK
    &phase=production      # production | commissioning
    &start=2026-06-01      # 可选
    &end=2026-08-01        # 可选
    &limit=90              # 1~365，默认 90
    &line=seat_line        # 多产线：seat_line | seat_rail
```

**响应结构**（`items` 与原版本完全兼容，仅新增字段）：

```json
{
  "device_id": "FS02",
  "metric_field": "weld_current",
  "index_type": "CPK",
  "phase": "production",

  "reference": {
    "safety_threshold": 1.67,
    "qualified_threshold": 1.33,
    "safety_label": "安全件要求 CPK≥1.67",
    "qualified_label": "一般件合格线 CPK≥1.33"
  },

  "items": [
    {
      "id": 1,
      "device_id": "FS02",
      "metric_field": "weld_current",
      "cpk_value": 1.42,
      "cp_value": 1.5,
      "mean": 128.0,
      "sigma": 2.1,
      "sample_size": 120,
      "capability_level": "qualified",
      "calculated_at": "2026-07-01 03:00:00",
      "source": "scheduler",
      "gap": -0.25,          // 新增：cpk − 1.67，可为负
      "level": "qualified",  // 新增：excellent | qualified | unqualified | unknown
      "level_label": "合格",  // 新增：中文标签
      "color": "#FF9800"     // 新增：等级配色
    }
  ],

  "summary": {
    "safety_threshold": 1.67,
    "qualified_threshold": 1.33,
    "count": 90,
    "latest": { "cpk": 1.52, "gap": -0.15, "calculated_at": "2026-08-01 03:00:00" },
    "min_cpk": 1.21,
    "max_cpk": 1.88,
    "avg_cpk": 1.56,
    "points_below_safety": 12,
    "below_ratio": 0.1333,
    "consecutive_below": 2,
    "trend": "down",           // up | down | flat | insufficient
    "current_level": "qualified",
    "current_level_label": "合格"
  }
}
```

### 字段语义速查

| 字段 | 含义 | 前端用途 |
|------|------|---------|
| `reference.safety_threshold` | 安全件阈值 1.67 | 参考虚线位置 |
| `reference.qualified_threshold` | 一般件合格线 1.33 | 第二条参考虚线（可选） |
| `items[].gap` | 与 1.67 的差距（可为负） | 逐点标注数值 |
| `items[].level_label` | 等级中文 | tooltip / 点颜色 |
| `items[].color` | 等级配色（绿/橙/红/灰） | 直接作为点/线颜色 |
| `summary.latest` | 最新 CPK 与 gap | 汇总卡片 |
| `summary.min/max/avg_cpk` | 区间统计 | 汇总卡片 |
| `summary.points_below_safety` | 低于 1.67 的历史点数 | 汇总卡片（风险提示） |
| `summary.consecutive_below` | 当前连续低于 1.67 次数 | 汇总卡片（恶化预警） |
| `summary.trend` | 趋势方向 | 汇总卡片箭头 |

### 等级配色（后端已下发，前端直接使用）

| level | 颜色 | 语义 |
|-------|------|------|
| `excellent` | `#4CAF50` 绿 | Cpk ≥ 1.67 达标 |
| `qualified` | `#FF9800` 橙 | 1.33 ≤ Cpk < 1.67 需关注 |
| `unqualified` | `#F44336` 红 | Cpk < 1.33 不合格 |
| `unknown` | `#9E9E9E` 灰 | 未计算 |

---

## 3. 页面布局（建议）

```
┌───────────────────────────────────────────────────────────┐
│  汇总卡片区（summary 驱动）                                  │
│  [当前 CPK 1.52] [Gap -0.15▼红] [趋势 ↓] [Min 1.21]        │
│  [Max 1.88] [低于1.67: 12次] [连续低于: 2次] [等级: 合格]    │
├───────────────────────────────────────────────────────────┤
│  ECharts 折线图                                            │
│   y: cpk_value           1.67 ─ ─ ─ ─ ─ ─ (红线: 安全阈值)   │
│   │                       1.33 ─ ─ ─ ─ (橙线: 合格线)       │
│   │   ╭╮      ╭─╮                                          │
│   │  ╭╯╰╮    ╭╯ ╰╮   [红色阴影区 = 低于1.67]               │
│   │ ╭╯  ╰──╮╭╯   ╰╮                                      │
│   │╭╯      ╰╯     ╰╮                                     │
│   └─────────────────────────────────────────────────►     │
│     x: calculated_at（日期，dataZoom 缩放）                  │
├───────────────────────────────────────────────────────────┤
│  图例 / 说明：绿≥1.67 达标 | 橙 1.33~1.67 关注 | 红<1.33 不合格│
└───────────────────────────────────────────────────────────┘
```

---

## 4. ECharts 核心实现要点

### 4.1 数据预处理

```js
const data = await fetch(
  `/api/quality/capability/trend/${device}/${metric}?limit=90&index_type=CPK`
).then(r => r.json());

const dates = data.items.map(i => i.calculated_at.slice(0, 10)); // 取日期
const cpks   = data.items.map(i => i.cpk_value);
const gaps   = data.items.map(i => i.gap);
const colors = data.items.map(i => i.color);
const SAFETY = data.reference.safety_threshold;       // 1.67
const QUAL   = data.reference.qualified_threshold;    // 1.33
```

### 4.2 主折线（等级着色点 + 逐点 gap 标注）

```js
series: [{
  name: 'CPK',
  type: 'line',
  data: data.items.map((it, idx) => ({
    value: it.cpk_value,
    symbol: 'circle',
    symbolSize: it.level === 'unqualified' ? 12 : 8,
    itemStyle: { color: it.color },           // 点按等级着色
  })),
  lineStyle: { color: '#2196F3', width: 2.5 },
  smooth: true,
  connectNulls: true,
  // 逐点 gap 标注（Gap 呈现方式 ③）
  label: {
    show: true,
    position: 'top',
    formatter: (p) => {
      const g = gaps[p.dataIndex];
      if (g == null) return '';
      const s = g >= 0 ? `+${g.toFixed(2)}` : g.toFixed(2);
      return `${s}`;
    },
    color: (p) => (gaps[p.dataIndex] < 0 ? '#F44336' : '#333333'),
    fontSize: 10,
  },
  // 悬停明细
  emphasis: { focus: 'series' },
}]
```

### 4.3 参考虚线（Gap 呈现方式 ①）

```js
// 1.67 安全件阈值线（红虚线）+ 1.33 合格线（橙虚线）
markLine: {
  silent: true,
  symbol: 'none',
  data: [
    { yAxis: SAFETY, lineStyle: { color: '#F44336', type: 'dashed', width: 2 },
      label: { formatter: data.reference.safety_label, color: '#F44336',
               position: 'end' } },
    { yAxis: QUAL, lineStyle: { color: '#FF9800', type: 'dashed', width: 1.5 },
      label: { formatter: data.reference.qualified_label, color: '#FF9800',
               position: 'end' } },
  ],
}
```

### 4.4 阴影填充（Gap 呈现方式 ②）

两种实现任选其一：

**方案 A（推荐）：markArea 标记低于 1.67 的整行区域**

```js
markArea: {
  silent: true,
  data: [[
    { yAxis: 0, name: '低于安全阈值', itemStyle: { color: 'rgba(244,67,54,0.08)' } },
    { yAxis: SAFETY },
  ]],
}
```

**方案 B：曲线与 1.67 之间的面积填充**（更精细，逐点反映缺口大小）

```js
// 用 stack 面积图模拟：series2 = max(0, 1.67 - cpk)
const belowArea = data.items.map(it => Math.max(0, (SAFETY - it.cpk_value) || 0));
series.push({
  name: 'Gap 面积',
  type: 'line',
  stack: 'gap',
  data: belowArea,
  lineStyle: { opacity: 0 },
  areaStyle: { color: 'rgba(244,67,54,0.15)' },
  symbol: 'none',
  tooltip: { show: false },
});
```

### 4.5 汇总卡片（Gap 呈现方式 ④）

直接渲染 `summary`，不参与图表：

```js
const s = data.summary;
// 卡片示例（可复用现有关卡组件）
const cards = [
  { label: '当前 CPK', value: s.latest.cpk?.toFixed(2), color: s.current_level === 'excellent' ? '#4CAF50' : s.current_level === 'unqualified' ? '#F44336' : '#FF9800' },
  { label: 'Gap(与1.67)', value: (s.latest.gap >= 0 ? '+' : '') + s.latest.gap?.toFixed(2), color: s.latest.gap < 0 ? '#F44336' : '#4CAF50' },
  { label: '趋势', value: { up: '↑ 上升', down: '↓ 下降', flat: '→ 平稳', insufficient: '—' }[s.trend] || '—' },
  { label: '最小值', value: s.min_cpk?.toFixed(2) },
  { label: '最大值', value: s.max_cpk?.toFixed(2) },
  { label: '低于1.67次数', value: `${s.points_below_safety} 次`, danger: s.points_below_safety > 0 },
  { label: '连续低于', value: `${s.consecutive_below} 次`, danger: s.consecutive_below >= 2 },
  { label: '等级', value: s.current_level_label },
];
```

### 4.6 tooltip 与坐标轴

```js
tooltip: {
  trigger: 'axis',
  formatter: (params) => {
    const it = data.items[params[0].dataIndex];
    return [
      `<b>${it.calculated_at}</b>`,
      `CPK: <b>${it.cpk_value?.toFixed(3)}</b>（${it.level_label}）`,
      `Gap: ${it.gap >= 0 ? '+' : ''}${it.gap?.toFixed(3)}（相对 1.67）`,
      `Cp: ${it.cp_value ?? '—'}`,
      `μ: ${it.mean ?? '—'}  σ: ${it.sigma ?? '—'}`,
      `样本量: ${it.sample_size ?? '—'}`,
    ].join('<br/>');
  },
},
yAxis: {
  type: 'value',
  name: 'CPK',
  min: (v) => Math.floor(Math.min(v.min, 0.9) * 10) / 10, // 预留低于 1.33 的空间
  splitLine: { lineStyle: { type: 'dashed' } },
},
xAxis: {
  type: 'category',
  data: dates,
  axisLabel: { rotate: 30 },
},
dataZoom: [{ type: 'inside' }, { type: 'slider', height: 20, bottom: 0 }],
```

---

## 5. 空数据 / 边界处理

| 场景 | 表现 |
|------|------|
| `items` 为空 | 展示空态插画 + 文案「该参数暂无 CPK 历史数据，请确认规格限配置与定时任务已启用」；`summary.latest` 为 null |
| 单点数据 | 正常绘制单点；汇总卡片趋势显示「—」 |
| 含 null cpk | 折线 `connectNulls: true` 断开；gap 不标注 |
| 数据不足（<20 样本） | 后端计算时已跳过；前端无需特殊处理 |
| CMK 场景 | `index_type=CMK` 时阈值线仍为 1.67（设备能力验收标准），卡片文案可标注「CMK（设备能力）」 |

---

## 6. 验收清单

- [ ] 请求 `GET /api/quality/capability/trend/fs02/weld_current?limit=90` 正常渲染折线图
- [ ] 1.67 红线（虚线）与 1.33 橙线（虚线）显示且带标签
- [ ] 低于 1.67 的区域有红色/黄色阴影
- [ ] 每个数据点上方标注 gap 数值（负值红色）
- [ ] 汇总卡片展示：当前 CPK、Gap、趋势、Min/Max、低于次数、连续低于、等级
- [ ] 悬停点显示明细 tooltip（时间 / CPK / Gap / Cp / μ / σ / 样本量）
- [ ] dataZoom 支持缩放与拖动
- [ ] 空数据展示空态
- [ ] `?line=seat_rail` 切换产线正常
