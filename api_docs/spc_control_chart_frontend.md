# SPC 控制图（Xbar-R / 稳定图 / 单值图 + 黄红两级预警）— 前端 ECharts 对接规格

> **版本**: v1.0
> **更新日期**: 2026-08-07
> **面向对象**: 前端工程师 / 大屏开发
> **后端接口**: `GET /api/quality/spc/chart-data/{device_id}/{metric_field}`（已扩展 chart_type）
> **配套文档**: `quality_api_frontend.md`（质量指标全量接口）、`cpk_trend_chart_frontend.md`（CPK 趋势图）
> **相关概念**: `SPC_CPK_CMK指标定义.md`

---

## 1. 目标

针对单个「设备 + 参数」提供三种 SPC 控制图，并按 **IATF16949 安全件**要求实现黄灯/红灯两级预警：

1. **单值图（individual）**：原有个体值控制图（CL±3σ），兼容旧前端。
2. **Xbar-R 子组图（xbar_r）**：按子组（默认 n=5）聚合的均值图 + 极差图，双图上下排列。
3. **Z 值稳定图（stabilized）**：小批量场景下 `z=(x̄−μ)/(σ/√n)` 标准化，限值恒定 ±3/±2，跨参数可对比。

预警分层：
- **黄灯（warning）**：连续2点超 2σ 或连续7点单调趋势 → 通知工艺员关注。
- **红灯（severe）**：连续3点超 3σ 或连续8点同侧 → 立即停机排查、启动 CAPA。
- **西部电气 8 准则（we8）**：原有规则继续保留（不替换），作为独立展示层。

---

## 2. 接口契约

### 2.1 控制图数据

```
GET /api/quality/spc/chart-data/{device_id}/{metric_field}
    ?chart_type=individual   # individual(默认) | xbar_r | stabilized
    &subgroup_size=5         # 2~10，仅 xbar_r / stabilized 生效，默认 5
    &start=-30d              # 时间窗口，默认 -30d
    &limit=20000             # 原始点数上限（沿用原参数）
    &line=seat_line          # 多产线：seat_line | seat_rail
```

**响应结构**（三类图表共用基础字段）：

```json
{
  "device_id": "FS02",
  "metric_field": "weld_current_a",
  "bucket": "seat_line_data",
  "start": "-30d",
  "sample_count": 120,
  "chart_type": "xbar_r",
  "subgroup_size": 5,
  "violations": []
}
```

#### A. `chart_type=individual`（默认，兼容旧版）

```json
{
  "chart_type": "individual",
  "points": [
    { "t": "2026-07-01T00:00:00Z", "v": 282.4, "x": 0 }   // x: 序号（后端已排好）
  ],
  "control_limits": { "cl": 284.0, "ucl": 287.0, "lcl": 281.0, "sigma": 1.0,
                      "sample_size": 120, "calculated_at": "2026-07-01 02:00:00" },
  "violations": [
    { "alarm_type": "beyond_ucl", "severity": "severe", "tier": null,
      "detail": "单点超出上控制限", "rule_index": 1, "index": 119 },
    { "alarm_type": "yellow_2sigma_2", "severity": "warning", "tier": "yellow",
      "detail": "连续2点超出同侧2σ（黄灯预警）", "rule_index": 9, "index": 118 }
  ]
}
```

#### B. `chart_type=xbar_r`（Xbar 图 + R 图）

```json
{
  "chart_type": "xbar_r",
  "subgroup_size": 5,
  "subgroups": [
    { "index": 1, "n": 5, "xbar": 282.4, "r": 5.0, "t": "2026-07-01T00:00:00Z" },
    { "index": 2, "n": 5, "xbar": 286.6, "r": 6.0, "t": "2026-07-01T00:05:00Z" }
  ],
  "xbar_limits": {
    "xbar_cl": 284.0, "xbar_ucl": 286.88, "xbar_lcl": 281.12,
    "r_cl": 5.0, "r_ucl": 10.57, "r_lcl": 0.0,
    "sigma_est": 2.15,
    "subgroup_size": 5, "subgroup_count": 24,
    "calculated_at": "2026-07-02 02:05:00", "source": "scheduler"
  },
  "control_limits": { "cl": 284.0, "ucl": 287.0, "lcl": 281.0 },  // 单值限值，供对比，可能为 null
  "violations": []
}
```

#### C. `chart_type=stabilized`（Z 值稳定图，实时计算不落库）

```json
{
  "chart_type": "stabilized",
  "subgroup_size": 5,
  "points": [
    { "t": "2026-07-01T00:00:00Z", "z": 1.2, "n": 5, "xbar": 285.0 }
  ],
  "limits":      { "ucl": 3.0, "cl": 0.0, "lcl": -3.0 },
  "limits_2sigma": { "ucl": 2.0, "cl": 0.0, "lcl": -2.0 },
  "baseline": { "cl": 284.0, "sigma": 1.0, "source": "control_limit" },
  "error": null        // 缺少基线时返回错误文案，如 "缺少有效基线（请先计算 SPC 控制限）"
}
```

### 2.2 报警列表（tier 筛选）

```
GET /api/quality/spc/alarms
    ?device_id=FS02&metric_field=weld_current_a
    &tier=yellow        # yellow | red | we8 | 缺省=全部
    &limit=50&offset=0
    &line=seat_line
```

**响应**（`items[]` 每条新增 `tier` 字段）：

```json
{
  "total": 3,
  "items": [
    { "id": 1, "device_id": "FS02", "metric_field": "weld_current_a",
      "alarm_type": "yellow_2sigma_2", "severity": "warning", "tier": "yellow",
      "detail": "连续2点超出同侧2σ（黄灯预警）", "event_time": "2026-07-01 03:00:00",
      "acknowledged": 0 },
    { "id": 2, "device_id": "FS02", "metric_field": "weld_current_a",
      "alarm_type": "red_run_8", "severity": "severe", "tier": "red",
      "detail": "连续8点位于中心线同侧（红灯行动）", "event_time": "2026-07-01 04:00:00",
      "acknowledged": 0 },
    { "id": 3, "device_id": "FS02", "metric_field": "weld_current_a",
      "alarm_type": "beyond_ucl", "severity": "severe", "tier": null,
      "detail": "单点超出上控制限", "event_time": "2026-07-01 05:00:00", "acknowledged": 1 }
  ]
}
```

---

## 3. 预警层级语义（前端必须遵守）

| tier | 颜色 | 含义 | 处置 | 对应规则（rule_index 9-12） |
|------|------|------|------|------------------------------|
| `yellow` 黄灯 | `#FFC107` 琥珀黄 | 过程出现异常倾向 | 通知工艺员关注 | 9 连续2点超2σ、10 连续7点单调趋势 |
| `red` 红灯 | `#F44336` 红 | 过程已失控 | 立即停机排查、启动 CAPA | 11 连续3点超3σ、12 连续8点同侧 |
| `null`（WE8） | `#9E9E9E` 灰 | 西部电气 8 准则触发 | 按原流程处理 | 1-8（beyond_ucl/lcl、run_9、trend_6…） |

> 规则 9-12 与西部电气 1-8 并行触发，**互不替代**。同一点可能同时命中黄灯与 WE8 规则，报警列表会各自成条（10 分钟去重）。

### 规则速查表（rule_index 9-12）

| rule_index | alarm_type | tier | 判据（严格不等式） |
|-----------|------------|------|---------------------|
| 9 | `yellow_2sigma_2` | yellow | 最近 2 点全部 > CL+2σ 或全部 < CL−2σ |
| 10 | `yellow_trend_7` | yellow | 最近 7 点单调上升或单调下降 |
| 11 | `red_3sigma_3` | red | 最近 3 点全部 > CL+3σ 或全部 < CL−3σ |
| 12 | `red_run_8` | red | 最近 8 点全部位于中心线同一侧 |

---

## 4. 页面布局（建议）

```
┌──────────────────────────────────────────────────────────────┐
│  图类型切换 Tab: [单值图] [Xbar-R] [Z稳定图]   子组大小: [5▾]  │
├──────────────────────────────────────────────────────────────┤
│  ┌─ 汇总条（黄红预警状态）───────────────────────────────┐   │
│  │  ● 当前黄灯: 2  |  ● 红灯: 0  | 最近报警: 2026-07-01  │   │
│  └───────────────────────────────────────────────────────┘   │
│  ┌─ Xbar 图（上）───────────────────────────────────────┐   │
│  │  · 折线: 子组均值 xbar                     UCL ┄┄┄    │   │
│  │  · 参考线: CL 实线、UCL/LCL 虚线                    │   │
│  │  · 超限点/判异点: 红/黄标记 + tooltip 规则文案        │   │
│  └───────────────────────────────────────────────────────┘   │
│  ┌─ R 图（下，与上共享 dataZoom）───────────────────────┐   │
│  │  · 折线: 子组极差 r                          UCL ┄┄┄  │   │
│  │  · R 图 LCL 常为 0（n≤6 时 D3=0，不画或贴 0 轴）      │   │
│  └───────────────────────────────────────────────────────┘   │
└──────────────────────────────────────────────────────────────┘
```

> **不推荐** 用双 y 轴合并 Xbar 与 R：两者量纲与限值逻辑不同，请用上下两个 grid 堆叠，共享 `dataZoom`（xAxisIndex: [0,1]）。

---

## 5. ECharts 实现要点

### 5.1 单值图（individual）

```js
option = {
  grid: { left: 64, right: 24, top: 40, bottom: 48 },
  tooltip: {
    trigger: 'axis',
    formatter: (ps) => {
      const p = ps[0];
      const row = points[p.dataIndex];
      const vio = violations.find(v => v.index === p.dataIndex);
      return `${row.t}<br/>数值: ${row.v}<br/>`
        + (vio ? `<span style="color:${tierColor(vio.tier)}">⚠ ${vio.detail}</span>` : '');
    }
  },
  dataZoom: [{ type: 'inside', xAxisIndex: 0 }, { type: 'slider', xAxisIndex: 0 }],
  series: [{
    type: 'line', data: points.map(p => p.v), showSymbol: false,
    markLine: {
      symbol: 'none', silent: true,
      data: [
        { yAxis: limits.ucl, lineStyle: { type: 'dashed', color: '#F44336' }, label: { formatter: 'UCL' } },
        { yAxis: limits.cl,  lineStyle: { color: '#2196F3' }, label: { formatter: 'CL' } },
        { yAxis: limits.lcl, lineStyle: { type: 'dashed', color: '#F44336' }, label: { formatter: 'LCL' } }
      ]
    },
    markPoint: { symbol: 'circle', data: violations.map(v => ({
      coord: [v.index, pointValue(v.index)], itemStyle: { color: tierColor(v.tier) }
    })) }
  }]
};
```

### 5.2 Xbar-R（双 grid 堆叠）

```js
option = {
  grid: [{ left: 64, right: 24, top: 48, height: '38%' },
         { left: 64, right: 24, top: '58%', height: '30%' }],
  xAxis: [{ type: 'category', data: subgroups.map(s => s.index) },
          { type: 'category', data: subgroups.map(s => s.index), gridIndex: 1 }],
  yAxis: [{ scale: true }, { scale: true, gridIndex: 1 }],
  dataZoom: [{ type: 'slider', xAxisIndex: [0, 1], top: '94%' }],
  series: [
    { // Xbar
      type: 'line', data: subgroups.map(s => s.xbar), showSymbol: true,
      markLine: { data: [
        { yAxis: L.xbar_ucl, lineStyle: { type: 'dashed', color: '#F44336' } },
        { yAxis: L.xbar_cl,  lineStyle: { color: '#2196F3' } },
        { yAxis: L.xbar_lcl, lineStyle: { type: 'dashed', color: '#F44336' } }
      ]}
    },
    { // R
      type: 'line', xAxisIndex: 1, yAxisIndex: 1,
      data: subgroups.map(s => s.r), showSymbol: true,
      markLine: { data: [
        { yAxis: L.r_ucl, lineStyle: { type: 'dashed', color: '#F44336' } },
        { yAxis: L.r_cl,  lineStyle: { color: '#2196F3' } },
        ...(L.r_lcl > 0 ? [{ yAxis: L.r_lcl, lineStyle: { type: 'dashed', color: '#F44336' } }] : [])
      ]}
    }
  ]
};
```

> 若 `xbar_limits` 为 `null`（尚无落库限值）：前端显示"该参数尚未生成 Xbar-R 控制限，请稍后或点击计算"，并隐藏 markLine（或仅显示本次窗口的 CL 均值虚线）。

### 5.3 Z 值稳定图（stabilized）

```js
option = {
  series: [{
    type: 'line', data: points.map(p => p.z), showSymbol: true,
    markLine: { data: [
      { yAxis: 3,  lineStyle: { type: 'dashed', color: '#F44336' }, label: { formatter: '+3σ' } },
      { yAxis: 2,  lineStyle: { type: 'dashed', color: '#FFC107' }, label: { formatter: '+2σ' } },
      { yAxis: 0,  lineStyle: { color: '#2196F3' }, label: { formatter: 'CL' } },
      { yAxis: -2, lineStyle: { type: 'dashed', color: '#FFC107' }, label: { formatter: '-2σ' } },
      { yAxis: -3, lineStyle: { type: 'dashed', color: '#F44336' }, label: { formatter: '-3σ' } }
    ]}
  }]
};
```

> `error` 非空时：图表区显示空态 + 错误文案（例如"缺少有效基线"），并提供"计算控制限"入口按钮。

### 5.4 报警徽标（tier badge）

| 数据来源 | 取色 | 样式 |
|---------|------|------|
| `violations[].tier` | `yellow → #FFC107` / `red → #F44336` / `null → #9E9E9E` | 实心圆点 + 规则文案 |
| 报警列表 `items[].tier` | 同上 | Tag：`黄灯` / `红灯` / `WE8` |

---

## 6. 字段语义速查

| 字段 | 含义 | 前端用途 |
|------|------|---------|
| `chart_type` | individual / xbar_r / stabilized | Tab 状态与渲染分支 |
| `subgroup_size` | 子组大小（2~10，默认 5） | 子组大小选择器回显 |
| `subgroups[].xbar/r` | 子组均值/极差 | Xbar/R 折线数据 |
| `xbar_limits.*` | Xbar 与 R 双控制限 + `sigma_est` | markLine；`null`=未生成 |
| `limits / limits_2sigma` | Z 图恒定 ±3 / ±2 限 | markLine（固定 3/2/0/-2/-3） |
| `baseline` | Z 图基线（μ 与 σ，来源 control_limit） | tooltip / 说明文案 |
| `points[].z` | 标准化 Z 值 | 稳定图折线 |
| `violations[].tier` | 黄/红/WE8 分层 | 点标记颜色 + tooltip |
| `alarms.items[].tier` | 报警分层（派生自 alarm_type） | 列表 Tag 与筛选 |
| `error` | stabilized 图错误文案 | 空态展示 |

---

## 7. 边界与空态处理

| 场景 | 处理 |
|------|------|
| `sample_count == 0` | 三图均显示"无数据"，不渲染折线 |
| 点数 < 子组大小 | xbar_r 的 subgroups 为空 → 提示"数据不足一个子组" |
| 子组数 < 10（计算端要求 ≥10） | `xbar_limits` 可能为 null → 按 5.2 空态处理 |
| `xbar_limits` 为 null | 隐藏 markLine，显示"尚未生成控制限" |
| stabilized 无基线 | `error` 非空 → 空态 + 计算按钮 |
| 折线点过多（>1000） | 后端已截断（individual 1000 / 子组 500 / Z 500），前端仍启用 dataZoom |
| R 图 LCL = 0（n≤6） | 不画 LCL 虚线，避免与 x 轴重叠 |

---

## 8. 验收清单

- [ ] 三个 Tab 可切换，URL 同步 `chart_type` 参数
- [ ] 单值图：UCL/CL/LCL 三条参考线正确；判异点用黄/红/灰标记
- [ ] Xbar-R：上下两图堆叠、共享 dataZoom；xbar_limits 为 null 时正确空态
- [ ] 稳定图：±2σ 黄线、±3σ 红线、CL 蓝线恒定；tooltip 显示 z 值与 xbar
- [ ] 报警列表 tier 筛选（yellow/red/we8）返回正确子集
- [ ] 黄灯规则（9、10）与红灯规则（11、12）报警在列表中出现，badge 颜色正确
- [ ] 与西部电气规则（tier=null 灰）并存展示，不互相覆盖
- [ ] 空数据 / 缺基线 / 数据不足子组 三个空态文案准确
