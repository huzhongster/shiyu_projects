# OEE 与停机接口（`/api/oee/*`）

> 三要素就绪度、六大损失、停机推断、缺口矩阵。共 **7 个 GET**。
>
> **本组接口的设计前提：当前数据下 OEE 整值算不出来，而且这不是精度问题。**
> 产量计数（模次计数器）与合格/废品数在时序库里完全不存在，
> 因此 `oee.value` 恒为 `null`。接口把「算不出来」当成一种**结论**返回，
> 而不是返回一个估算值。前端不得自己补一个百分比。

- 服务地址：`http://127.0.0.1:8020`
- 统一响应包：`{"status": "ok", "data": ...}`
- 统一错误包：`{"detail": {"error": "<code>", "message": "<中文说明>"}}`

| HTTP | `error` | 触发条件 |
|---|---|---|
| 404 | `not_found` / `device_not_found` | 设备号不存在、KPI 编号未注册 |
| 400 | `device_unsupported` | 设备存在但没有 `PW_T_CYC` 点位（如清洗机） |
| 400 | `invalid_argument` | 时间窗非法、数据量不足 |
| 400 | `skill_runtime_error` | 内核取数前置校验失败 |

通用查询参数：

| 参数 | 类型 | 说明 |
|---|---|---|
| `device` | string | 设备号，如 `SP-YZ-JQ0443`。**缺省时按数据量自动选**（当前即 `SP-YZ-JQ0443` 11#布勒压铸机）。显式传未知设备 → 404 |
| `start` / `stop` | string | ISO8601（`2026-08-01T00:00:00+08:00`）或纯日期（`2026-08-01`，`stop` 自动补成当天 `23:59:59`） |

---

## 1. `GET /api/oee/readiness` — 三要素就绪度与整值门禁

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `device` / `start` / `stop` | — | — | 见上 |
| `with_proxy` | bool | `true` | 是否计算可用率的循环时间代理值 |

```json
{
  "status": "ok",
  "data": {
    "oee": {
      "value": null,
      "text": "—（整值禁止输出）",
      "allowed": false,
      "reason": "可用率 Availability partial：…；性能率 Performance blocked：#14 锤头（冲头）累计行程/次数 …；合格率 Quality blocked：#54 不良分类（废品/返工/让步）…",
      "elementsReady": 0,
      "elementsMeasured": 0,
      "elementsTotal": 3,
      "blockers": ["#59", "#14", "#54"]
    },
    "elements": [
      {
        "id": "oee.availability", "name": "可用率", "status": "partial",
        "statusText": "部分就绪", "source": "proxy", "sourceText": "代理推断",
        "value": null, "proxyValue": 0.7106877491153187,
        "formula": "A = 实际运行时间 / 计划生产时间",
        "needs": "需要设备状态流（开机/停机时刻，清单第 59 项）…",
        "have": ["#45 实际循环时间 Cycle Time（已有真实数据）", "…"],
        "missing": ["（缺失，当前用代理）#59 开机/停机时刻与时长…"],
        "unlock": ["补采集清单第 59 项「开机/停机时刻与时长」（P0 / MES / PLC 事件 / 事件）"]
      },
      { "id": "oee.performance", "status": "blocked", "value": null, "…": "…" },
      { "id": "oee.quality",     "status": "blocked", "value": null, "…": "…" }
    ],
    "availability": {
      "value": 0.7106877491153187, "runSec": 36300.50956,
      "downSec": 14777.49144, "windowSec": 51078.001,
      "expr": "1 − 14777s ÷ 51078s", "source": "proxy", "confidence": "low",
      "note": "分母是「首个到最后一个有效读数」的跨度，不是 24 h…"
    },
    "lossTree": { "…": "同 /api/oee/loss-tree 的 data" },
    "downtime": { "source": "inferred", "device": "SP-YZ-JQ0443", "events": [], "totals": {} },
    "window": { "…": "…" },
    "device": "SP-YZ-JQ0443",
    "source": "inferred",
    "caveats": ["…"],
    "staleWarning": null
  }
}
```

**前端渲染约定**

1. `data.oee.allowed === false` ⇒ **不得渲染任何 OEE 百分比**，显示破折号 +
   `data.oee.reason`。这是硬约束，不是降级提示。
2. `elements[].status` 取值只有三种：`ready` / `partial` / `blocked`。
   `partial` 且 `source === "proxy"` 时必须同时显示 `proxyValue` 与「代理推断」标签。
3. `elements[].value` 在 `partial`/`blocked` 下恒为 `null`，不要再取 `proxyValue` 当 `value` 用。

---

## 2. `GET /api/oee/loss-tree` — 六大损失结构

| 参数 | 类型 | 说明 |
|---|---|---|
| `takt` | float > 0 | 理论节拍（秒）。缺省读 `cycle_time.takt_time_s`，**当前为 `null`** |

```json
{
  "status": "ok",
  "data": {
    "ok": true,
    "nodes": [
      { "no": 1, "code": "fault", "name": "故障停机", "element": "oee.availability",
        "elementName": "可用率", "quantified": true, "attributed": false,
        "sec": 12353.697429999998, "hours": 3.431582619444444, "text": "3.43 h",
        "count": 8, "reason": null },
      { "no": 2, "code": "setup",  "…": "换模调整" },
      { "no": 3, "code": "micro_stop", "quantified": false, "reason": "缺…" },
      { "no": 4, "code": "speed",  "quantified": false },
      { "no": 5, "code": "scrap",  "quantified": false },
      { "no": 6, "code": "startup","quantified": false }
    ],
    "groups": [ "…" ],
    "quantifiedCount": 2,
    "attributedCount": 0,
    "quantifiedHours": 4.104858733333333,
    "coverage": "…",
    "source": "inferred",
    "caveat": "…"
  }
}
```

- `quantified` = **能不能算出量**（秒/小时），`attributed` = **知不知道原因**。
  当前只有 `fault`（故障停机，实为长间隔推断）与 `setup`（换模）能量化，
  `attributedCount` 为 `0` —— 没有报警表与维修记录，任何「原因」都是猜的。
- `reason` 非 `null` 表示该项连量都算不出，字段里写明缺的是什么。

---

## 3. `GET /api/oee/unlock` — 出整值要补什么

无参数。

```json
{
  "status": "ok",
  "data": {
    "oeeAllowed": false,
    "reason": "…",
    "elements": [
      { "id": "oee.availability", "status": "partial", "…": "…" },
      { "id": "oee.performance", "status": "blocked", "…": "…" },
      { "id": "oee.quality",     "status": "blocked", "…": "…" }
    ],
    "order": [ "…P0 → P1 → P2 补齐顺序…" ],
    "orderNote": "…",
    "note": "补齐后不需要改代码：cc_kpi.integer_allowed() 会自动放行"
  }
}
```

---

## 4. `GET /api/oee/downtime/events` — 停机事件清单

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `source` | string | `inferred` | `inferred`（推断）/ `mes`（MES 停机流，当前不可用会自动回退并记 `sourceFallback`） |

```json
{
  "status": "ok",
  "data": {
    "source": "inferred",
    "sourceRequested": "inferred",
    "sourceFallback": null,
    "device": "SP-YZ-JQ0443",
    "param": "PW_T_CYC",
    "medianCycleSec": 94.38702,
    "events": [
      { "seq": 1, "startMs": 1785549112000, "…": "起止时刻、时长、分档、班次" }
    ],
    "totals": {
      "count": 23, "allCount": 23,
      "seconds": 14777.49144, "hours": 4.104858733333333, "text": "4.10 h",
      "byBucket": [
        { "code": "long",  "label": "长停 （≥30 min）", "count": 2, "sec": 8573.47546 },
        { "code": "mid",   "label": "中停（5–30 min）", "count": 6, "sec": 3780.22197 },
        { "code": "short", "label": "短停（1–5 min）",  "count": 13, "sec": 2312.0 },
        { "code": "micro", "label": "瞬时停（<1 min）", "count": 2,  "sec": 112.0 }
      ],
      "byShift": [ { "code": "A", "count": 18, "sec": 7373.0 }, { "code": "B", "count": 5, "sec": 7404.0 } ]
    },
    "quality": { "…": "…" },
    "prepare": { "…": "…" },
    "sources": { "…": "各数据源可用性" }
  }
}
```

**口径（必须原样传达给用户）**

- 时序库里 `equipment_status` / `equipment_alarm` **两张测量都不存在**，
  停机时刻由 `PW_T_CYC` 相邻读数的长间隔反推 ⇒ `source` 恒为 `inferred`，
  前端必须显示「推断」，不得显示「故障停机中」。
- 判定前先**去重连续相同读数**：48 次长间隔 → 23 次事件
  （直接求和会得到 31,916 s，虚高 2.2 倍）。
- 实测：**23 次 / 14,777.5 s / 4.10 h**，跨班次事件 0 次。

---

## 5. `GET /api/oee/downtime/summary` — 停机总览

| 参数 | 类型 | 说明 |
|---|---|---|
| `source` | string | 同 4 |
| `takt` | float > 0 | 理论节拍，用于把停机秒数换成「损失模次」。缺省读配置（当前 `null`） |

```json
{
  "status": "ok",
  "data": {
    "device": "SP-YZ-JQ0443", "param": "PW_T_CYC",
    "source": "inferred", "sourceFallback": null,
    "medianCycleSec": 94.38702,
    "totals": { "count": 23, "seconds": 14777.49144, "text": "4.10 h", "…": "…" },
    "byShift": [ "…" ],
    "quality": { "…" },
    "mtbf": {
      "ok": true, "count": 8,
      "downSec": 12353.69743, "runSec": 38724.30357, "windowSec": 51078.001,
      "mtbfSec": 4840.53794625, "mttrSec": 1544.21217875,
      "mtbfHours": 1.3445938739583332, "mttrMin": 25.736869645833334,
      "source": "inferred", "confidence": "low"
    },
    "impact": {
      "basis": "median_cycle", "basisSec": 94.38702,
      "downSec": 14777.49144, "lostCycles": 156.5627502595166,
      "byBucket": [ "…" ]
    },
    "lossTree": { "…": "同 /api/oee/loss-tree" },
    "sources": { "…" }, "prepare": { "…" }
  }
}
```

**MTBF 的口径容易误读**：`mtbf.count` 只统计 `counted=true` 的分档
（长停 + 中停 = 8 次），短停与瞬时停不进 MTBF，但**进** `totals`。
所以 `mtbf.downSec`（12,353 s）小于 `totals.seconds`（14,777 s）是设计如此。

`impact.lostCycles` 是「按中位循环时间折算的损失模次」，**不是产量计数**，
不能用它反推性能率 —— 性能率的分子分母都需要真实计数器。

---

## 6. `GET /api/oee/downtime/mtbf` — MTBF / MTTR

参数同 4（无 `source`）。返回 `mtbf` 对象本体，另加 `device` 与 `source`：

```json
{
  "status": "ok",
  "data": {
    "ok": true, "count": 8, "mtbfHours": 1.3445938739583332, "mttrMin": 25.736869645833334,
    "downSec": 12353.69743, "runSec": 38724.30357, "windowSec": 51078.001,
    "source": "inferred", "confidence": "low", "device": "SP-YZ-JQ0443"
  }
}
```

---

## 7. `GET /api/oee/gap` — 某个 KPI 被哪些缺失采集项卡住

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `kpi` | string | `oee` | 见 `cc_kpi.all_ids()`：`oee`、`oee.availability`、`oee.performance`、`oee.quality`、`downtime.total`、`cycle.time`、`quality.cpk` … |

```json
{
  "status": "ok",
  "data": {
    "kpi": {
      "id": "oee", "label": "设备综合效率 OEE", "status": "blocked", "source": "none",
      "integer_output_allowed": false,
      "integer_output_reason": "…"
    },
    "requirements": [
      { "no": 14, "cat": "A", "sub": "压射系统", "name": "锤头（冲头）累计行程/次数",
        "pri": "P0", "status": "absent", "readiness": "blocked", "severity": "阻塞",
        "reason": "没有模次计数器…", "action": "按 OPC UA 接入「n_shots_cum」，频率 每模次" },
      { "no": 54, "…": "不良分类（废品/返工/让步）" },
      { "no": 59, "…": "开机/停机时刻与时长" }
    ],
    "satisfied": [ { "no": 45, "name": "实际循环时间 Cycle Time", "status": "present" } ],
    "unlock": [ "…" ],
    "blocking_components": { "oee.availability": { "…": "…" }, "…": "…" }
  }
}
```

`requirements` 是**还缺的**采集项（83 项清单里被本次 KPI 需要、但状态非 `present` 的），
`satisfied` 是**已满足的**。前端应两者都展示，否则用户看不出「还差多少」。

---

## 附：三要素当前状态速查

| 要素 | status | source | 卡在哪 |
|---|---|---|---|
| `oee.availability` 可用率 | `partial` | `proxy`（代理） | 缺 #59 开机/停机时刻与时长 → 用长读数间隔推断 |
| `oee.performance` 性能率 | `blocked` | `none` | 缺 #14 锤头累计行程/次数（无模次计数器）+ 理论节拍 `takt_time_s = null` |
| `oee.quality` 合格率 | `blocked` | `none` | 缺 #54 不良分类 + 无 NG 计数 |

补齐后**不需要改任何代码**：门禁的唯一实现在 `cc_kpi.integer_allowed()`，
`cc_kpi` 判定放行后本接口的 `oee.value` 自动出现数值。

## 附：三句话必须写在任何 OEE 结论里

1. 整值不可输出，缺的是产量计数与合格/废品数，不是精度。
2. 停机是 `source=inferred` 的**推断值**，不是设备状态记录。
3. 只有 2026-08-01 单日数据 ⇒ 不做同比/环比/周月趋势；
   可用率代理分母是 14.19 h（首个到末个有效读数），不是 24 h、也不是计划时间。
