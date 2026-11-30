# 时序数据接口 `/api/ts/*`

面向**设备 / 点位 / 原始读数**的通用时序底座接口，共 13 个。
质量层（`/api/quality/*`）、Agent 工具层（`tools/`）、技能层
（`skills/_shared/cc_db.py`）最终都走同一套 Flux 取数口，口径一致。

- 前缀：`/api/ts`
- 鉴权：无（内网部署，`auth: "disabled"`）
- 时序库：InfluxDB 2.1.1，bucket `changcheng_line_ts`，measurement `equipment_ts`，field `paramValue`
- 当前库内数据范围：**2026-08-01 00:00:01 ~ 2026-08-01 23:59:58**（单日）

---

## 1. 通用约定

### 1.1 时间参数 `start` / `end`

`start`（起始）与 `end`（结束）都支持以下写法：

| 写法 | 例子 | 说明 |
|---|---|---|
| 纯日期 | `2026-08-01` | 作为 `start` 是当天 `00:00:00`；作为 `end` **自动补成当天 `23:59:59`** |
| 日期 + 时间 | `2026-08-01 08:00:00` | URL 里空格必须编码成 `%20` |
| RFC3339 | `2026-08-01T08:00:00+08:00` | 带时区，推荐前端直接用 |
| 相对量 | `-24h` / `-7d` / `now()` | 以服务器时间为基准 |
| 时间戳 | `1785513601001`（13 位 ms） | 10 位按秒处理 |

规则：

1. **两者都不传** → 用库内数据真实首末时间（`/api/ts/range` 的 `firstMs`/`lastMs`）。
2. **只传 `start`** → `end` 补成数据最后一条的时间。
3. **`start >= end`** → `400 bad_time_range`，不会走到 Flux。
4. **日期写错** → `400 bad_time_range`，附可选格式清单。

> ⚠️ 纯日期 `end` 补 `23:59:59` 是有意的：如果补成 `00:00:00`，
> `start=end=2026-08-01` 就会构成**零宽区间**，InfluxDB 直接报
> `cannot query an empty range`（早期版本这里会变成 HTTP 500）。
> 现在这条规则在 `core/ts_source.resolve_range` 与 `core/samples.load`
> 两个 seam 统一实施，任何入口都不会漏。

### 1.2 空值与软失败

- 点位不存在 → `404 unknown_param`，message 里带该设备的全部可选点位。
- 设备不存在 → `404 unknown_device`，message 里带全部可选设备。
- 时间窗内没有读数 → **HTTP 200**，`count: 0` + `empty_params` 列出空点位。
  「查不到」是正常业务结果，不是错误。
- 点位不可统计（恒定值 / 全无效）→ HTTP 200，但 `guard.skip=true`，
  `guard.code` 为 `constant` / `all_invalid`，`guard.hint` 给出原因。

### 1.3 单位与规范限的「待确认」状态

字典里 `unit` / `lsl` / `usl` / `target` 目前**全为 null**（图纸未录入）；
实际规范限以 `conf/cc_spec_limits.json` 为准（可能已有派生/试运行限）。因此：

- `unit.value = null`，`unit.candidate` 给推断值，`unit.source = "pending"`；
- `unit_display = "unit-unconfirmed"`，前端应显示「单位待确认」而不是数字；
- `limitSource = "pending"`，`has_spec = false`。

---

## 2. 元数据接口

### 2.1 `GET /api/ts/config` — 时序底座配置（脱敏）

无参数。token 一律返回 `***`。

```json
{
  "status": "ok",
  "influxdb": {
    "url": "http://...:8086", "org": "...", "bucket": "changcheng_line_ts",
    "measurement": "equipment_ts", "reject_measurement": "...", "token": "***"
  },
  "agg_fns": ["mean","min","max","last","first","sum","count","median","stddev","spread"],
  "agg_windows": ["10s","30s","1m","5m","10m","15m","30m","1h","2h","4h","8h","1d"],
  "limit_default": 20000,
  "limit_max": 200000,
  "spc_config": {
    "cpk_good": 1.33, "cpk_marginal": 1.0, "requires_spec": true,
    "suggested_k": 3.0, "chart_kind": "I-MR", "min_subgroups": 20,
    "cycle_param": "PW_T_CYC", "idle_cap_ratio": 1.5
  }
}
```

### 2.2 `GET /api/ts/range` — 库内数据真实范围

无参数。用于决定默认时间窗（库里只有一天，`-24h` 之类的相对窗口一定返回空）。

```json
{"status":"ok","firstMs":1785513601001,"lastMs":1785599998000,
 "firstLocal":"2026-08-01 00:00:01","lastLocal":"2026-08-01 23:59:58",
 "rows":208527,"spanHours":24.0,
 "bucket":"changcheng_line_ts","measurement":"equipment_ts","field":"paramValue"}
```

### 2.3 `GET /api/ts/line` — 产线主数据 + 设备清单 + 班次

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `live` | bool | `false` | `true` 时额外查一次库，把 `totals.rows_live` 填上 |

```json
{
  "status": "ok",
  "line": {
    "lineCode": "CC-DIECAST", "lineName": "长城汽车压铸车间",
    "workshop": "压铸车间", "timezone": "Asia/Shanghai",
    "shifts": {
      "A": {"start":"08:00","end":"20:00","name":"白班"},
      "B": {"start":"20:00","end":"08:00","name":"夜班"},
      "note": "北京时间。未落在 A 班区间的一律归 B 班，由 ts_common.resolve_shift() 统一判定。"
    }
  },
  "device_count": 4,
  "devices": [ { "deviceId":"SP-YZ-JQ0443", "deviceName":"11#布勒压铸机",
                 "deviceKind":"die_casting_machine", "pointCount":59,
                 "rowCount":143602, "tsdbSeries":"cc_diecast_sp_yz_jq0443",
                 "by_guard":{"ok":13,"constant":43,"all_invalid":3} } ],
  "totals": {"points":78, "rows_dict":212847, "rows_live": null},
  "data_range": null, "start": null, "stop": null
}
```

> 班次判定**只有一份实现**（`ts_common.resolve_shift()`）：`08:00–20:00` 白班 A，
> 其余（含跨零点）夜班 B。

### 2.4 `GET /api/ts/devices` — 设备清单

| 参数 | 类型 | 说明 |
|---|---|---|
| `keyword` | str | 按设备 id / 名称模糊过滤 |
| `kind` | str | 设备类型：`die_casting_machine` / `machining_center` / `washing_machine` / `tightening_machine` |
| `fields` | str | 逗号分隔，控制 `devices[]` 里返回哪些字段（瘦身用） |

```json
{"status":"ok","count":4,"devices":[...],
 "summary":{"by_kind":{"die_casting_machine":1,"machining_center":1,
                       "washing_machine":1,"tightening_machine":1},
            "n_kinds":4,"point_count":78,"row_count":212847},
 "line":{...}}
```

### 2.5 `GET /api/ts/devices/{device_id}` — 单设备详情

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `live` | bool | `false` | `true` 时现查一次库校验 `rowCount` |

```json
{"status":"ok",
 "data":{"deviceId":"SP-YZ-JQ0648","deviceName":"加工中心",
         "deviceKind":"machining_center","deviceKindName":"加工中心(CNC)",
         "vendor":null,"workstationCode":"CC-CNC-01","lineCode":"CC-DIECAST",
         "workshop":"压铸车间","pointCount":12,"rowCount":59064,
         "tsdbSeries":"cc_diecast_sp_yz_jq0648","note":"CNC 通用点位：..."},
 "points":[ ...同 /points 的单个元素... ],
 "summary":{"by_guard":{"ok":8,"constant":4},"n_usable":8,"n_with_spec":0}}
```

### 2.6 `GET /api/ts/devices/{device_id}/points` — 点位清单

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `keyword` | str | — | 按 paramCode / 中文名模糊过滤 |
| `usable_only` | bool | `false` | `true` 只返回能进统计的点位（`usableForStatistics=true`） |
| `live` | bool | `false` | `true` 时用**库内实测**覆盖 `stats`（见下） |

**关于 `stats` 的来源（很重要）**：默认 `stats` 来自 `dict/point_dictionary.json`，
那是**建库当时那份 CSV 的剖面**（本项目 = 2026-08-01 一天）。之后倒灌历史数据，
字典不会自己更新，于是前端把 `stats.lastTsMs` 当作时间轴末端、把滑块夹进
`[firstTsMs, lastTsMs]`，就永远只能拉到第一天。

带 `live=true` 时后端现查库（Flux 侧聚合，单设备约 0.15 s）覆盖
`count / firstTsMs / lastTsMs / firstTsLocal / lastTsLocal / min / max`，并在
`stats.live=true` 与顶层 `stats_source="influx"` 上标注来源；
`mean / distinct / sampleValues / interval*` 仍是字典里的 CSV 剖面（前端不用它们画时间轴）。

```bash
curl 'http://127.0.0.1:8020/api/ts/devices/SP-YZ-JQ0443/points?live=true'
# → stats_source=influx, summary.rows=1200320,
#   stats.lastTsLocal=2026-08-10 23:59:58（字典里写的是 2026-08-01 23:59:06）
```

单点元素（节选，真实值）：

```json
{
  "deviceId":"SP-YZ-JQ0648","deviceName":"加工中心",
  "paramCode":"FEED_RATE","propertyName":"当前进给速度",
  "category":"FEED","physicalQuantity":"velocity",
  "dataType":"ANALOG","valueMode":"event_driven","semantics":"instant",
  "aggregation":"mean","decimals":4,
  "unit":null,"unitCandidate":"m/s","unitSource":"pending",
  "lsl":null,"usl":null,"target":null,"limitSource":"pending",
  "meaning":null,"meaningSource":"csv.property_name","meaningConfirmed":false,
  "dataQuality":"good","usableForStatistics":true,"needsLongerWindow":false,
  "stats":{
    "count":11493,"badRows":0,"distinct":4644,
    "min":0.0,"max":1916.167,"mean":204.146337,
    "sampleValues":[0.0,115.4667,277.5833,421.6833,1916.167],
    "firstTsMs":1785513601001,"lastTsMs":1785599955000,
    "firstTsLocal":"2026-08-01 00:00:01","lastTsLocal":"2026-08-01 23:59:15",
    "intervalP50Ms":3000.0,"intervalP95Ms":59000.0,
    "intervalMaxMs":232000,"intervalSpread":19.6667
  },
  "unit_display":"unit-unconfirmed","has_spec":false,
  "guard":{"skip":false,"code":"ok","reason":"","hint":"","samples":11493}
}
```

`guard.code` 取值：

| code | 含义 | skip |
|---|---|---|
| `ok` | 可分析 | false |
| `constant` | 全窗口恒定不动（采集链路停摆或设定值） | true |
| `all_invalid` | 全是 NaN / 布尔 / 非数值 | true |
| `too_few` | 样本数不足 | true |

### 2.7 `GET /api/ts/devices/{device_id}/points/{param}` — 单点位元信息

```json
{"status":"ok",
 "point":{"paramCode":"FEED_RATE","propertyName":"当前进给速度",
          "unit":{"value":null,"candidate":"m/s","basis":"由中文物理量「velocity」推断，需现场确认",
                  "source":"pending","confirmed":false,"display":"unit-unconfirmed"},
          "meaning":{"value":null,"confirmed":false,"source":"csv.property_name"},
          "limits":{"lsl":null,"usl":null,"target":null,"source":"pending",
                    "has_spec":false,"has_target":false},
          "stats":{...},"guard":{...}},
 "spc_config":{"cpk_good":1.33,"cpk_marginal":1.0,"requires_spec":true,
               "suggested_k":3.0,"chart_kind":"I-MR","min_subgroups":20,
               "cycle_param":"PW_T_CYC","idle_cap_ratio":1.5}}
```

---

## 3. 取数接口

### 3.1 `GET /api/ts/devices/{device_id}/data` — 按时间范围查原始读数

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `start` / `end` | str | 数据真实范围 | 见 §1.1 |
| `params` | str | 全部 | 逗号分隔点位 |
| `fields` | str | — | 逗号分隔，控制返回哪些列 |
| `limit` | int | `20000`（1–200000） | **每个点位**的上限（`limit_scope: "per_param"`） |

```json
{"status":"ok","device_id":"SP-YZ-JQ0648","device_name":"加工中心",
 "start":"2026-08-01T00:00:00+08:00","stop":"2026-08-01T23:59:59+08:00",
 "start_local":"2026-08-01 00:00:00","stop_local":"2026-08-01 23:59:59",
 "limit":20000,"limit_scope":"per_param","count":11493,
 "records":[{"_ts_ms":1785513601001,"_time":"2026-08-01 00:00:01",
             "FEED_RATE":0.0,"_value":0.0}],
 "per_series":{"FEED_RATE":11493},
 "capped":false,"truncated_params":[],"empty_params":[],
 "field_summary":{"FEED_RATE":{"count":11493,"min":0.0,"max":1916.167}}}
```

> `capped=true` 表示触发了 `limit` 截断，`truncated_params` 列出被截断的点位——
> 做统计前必须先检查，截断后的样本不能用于 CPK。

### 3.2 `GET /api/ts/devices/{device_id}/latest` — 各点位最新读数

参数同 `/data`（`params` / `fields` / `start` / `end`，`limit` 不开放）。

在 `/data` 的响应之上追加：

```json
{"latest_values":{"FEED_RATE":1916.167,"SPINDLE_SPEED":0.0},
 "latest_time":"2026-08-01 23:59:15","latest_ms":1785599955000,"n_params":12,
 "run_status":"UNKNOWN","run_status_label":"未知","alarm_code":null}
```

`run_status` 由点位族推断，当前数据不足以判定，固定 `UNKNOWN`。

### 3.3 `GET /api/ts/devices/{device_id}/stats` — 描述统计

| 参数 | 类型 | 说明 |
|---|---|---|
| `start` / `end` | str | 见 §1.1 |
| `params` / `fields` | str | 点位 / 字段过滤 |

```json
{"status":"ok","device_id":"SP-YZ-JQ0648","start":"...","stop":"...",
 "count":1,
 "stats":{"FEED_RATE":{"paramCode":"FEED_RATE","paramName":"当前进给速度",
   "unit":null,"dataType":"ANALOG","count":11493,
   "min":0.0,"max":1916.167,"mean":204.14633654938137,
   "std":298.3741023001291,"cv":1.4615697119206192,
   "p50":38.55,"p95":682.2332999999996,
   "first_ms":1785513601001,"last_ms":1785599955000,
   "first_time":"2026-08-01 00:00:01","last_time":"2026-08-01 23:59:15",
   "guard":{"skip":false,"code":"ok","reason":"","hint":"","samples":11493}}},
 "empty_params":[],
 "note":"统计基于**原始读数**（含停机累计长读数、冻结前缀、重复上报）..."}
```

> ⚠️ 这里是**原始读数**口径，不做清洗。`PW_T_CYC` 这类循环时间点位的 `max`
> 会被停机累计值抬高几个数量级。要做过程分析请用 `/samples?profile=spc`
> 或 `/api/quality/*`。

### 3.4 `GET /api/ts/devices/{device_id}/samples` — 样本序列（含数据准备说明）

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `param` | str | **必填** | 单点位（样本序列一次只取一个） |
| `start` / `end` | str | 数据真实范围 | 见 §1.1 |
| `profile` | str | `spc` | `spc` = 冻结裁剪 + 长读数剔除 + 连续重复压并；`raw` = 原样 |
| `with_values` | bool | `true` | `false` 时只返回 `pipeline_info`，省带宽 |

```json
{"status":"ok","device_id":"SP-YZ-JQ0648","param":"FEED_RATE","count":10857,
 "pipeline_info":{
   "profile":"spc","raw_count":11493,"kept":10857,
   "trimmed":false,"dropped":0,"long_dropped":0,"dup_removed":636,
   "runs":10857,"cap":null,
   "raw_first_ms":1785513601001,"raw_last_ms":1785599955000,
   "note":"未做冻结裁剪（原始 11493 个读数）；压掉 636 个连续重复上报（剩 10857 段不同取值；采样比过程快，同一读数会被重复上报多次）。",
   "detail":{"rawCount":11493,"trimmed":false,"dropped":0,"longDropped":0,
             "dupRemoved":636,"cap":null,"runs":10857,
             "warmupSec":300.0,"series":[],"skipped":[],"n":10857}},
 "profile_list":["raw","spc"],
 "samples":[[1785513601001,0.0],[1785513631001,115.4667]]}
```

`samples` 是 `[ts_ms, value]` 二元组数组。**质量层内部强制 `profile=spc`**，
只有 `/api/ts` 这一层允许 `raw`（用于「忠实返回」场景）。

### 3.5 `GET /api/ts/devices/{device_id}/aggregate` — 按窗口聚合

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `start` / `end` | str | 数据真实范围 | 见 §1.1 |
| `window` | str | `5m` | 可选值见 `/config` 的 `agg_windows` |
| `fn` | str | `mean` | 可选值见 `/config` 的 `agg_fns` |
| `params` / `fields` | str | 全部 | 过滤 |

```json
{"status":"ok","device_id":"SP-YZ-JQ0648","window":"5m","fn":"mean","count":288,
 "records":[{"_time":"2026-08-01 00:00:00","FEED_RATE":12.3}],
 "per_series":{"FEED_RATE":288},"fallback_per_series":{"FEED_RATE":288},
 "degraded_params":[],"empty_params":[]}
```

`fallback_per_series` 记录每个点位**实际**用的聚合函数：当某点位在窗口内
无数据、Flux `aggregateWindow` 会丢点时，服务端会退化成 `last` 补齐，
该点位在 `fallback_per_series` 里的数值会与 `fn` 语义不同——做趋势图时请
优先看它。`degraded_params` 列出发生了降级的点位。

非法 `fn` → `400 bad_argument`，message 带可选清单。

### 3.6 `GET /api/ts/devices/{device_id}/readiness` — 点位可分析性判定

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `param` | str | **必填** | 单点位 |
| `start` / `end` | str | 数据真实范围 | 见 §1.1 |

```json
{"status":"ok",
 "data":{"device_id":"SP-YZ-JQ0648","param":"FEED_RATE",
         "param_name":"当前进给速度","data_type":"ANALOG","value_mode":"event_driven",
         "n":10857,
         "guard":{"skip":false,"code":"ok","reason":"","hint":"","samples":10857},
         "analyzable":true,
         "limits":{"lsl":null,"usl":null,"target":null,"source":"pending",
                   "has_spec":false,"has_target":false},
         "unit":{"value":null,"candidate":"m/s","source":"pending","display":"unit-unconfirmed"},
         "pipeline_info":{...同 /samples...}}}
```

这是「能不能进入 SPC / 能力分析」的**单一判定口**：
`analyzable=true` 才能算控制图；`limits.has_spec=true` 才能算 Cp/Cpk。

---

## 4. 错误码

| HTTP | `error` | 触发条件 |
|---|---|---|
| 400 | `bad_time_range` | 时间格式无法识别；`start >= end`（含纯日期零宽） |
| 400 | `bad_argument` | `fn` / `window` / `profile` 等枚举值非法 |
| 404 | `unknown_device` | 设备 id 不在字典里 |
| 404 | `unknown_param` | 点位不在该设备下 |
| 503 | `ts_unavailable` | InfluxDB 不可达 / token 无效 |

错误体现在统一为：

```json
{"detail": {"error": "bad_time_range", "message": "时间窗非法：..."}}
```

---

## 5. 相关接口

- 质量层（SPC / 能力指数 / 规范限）：`api_docs/quality_spc_api.md`、`api_docs/capability_api.md`、`api_docs/spec_limits_api.md`
- 对话层：`api_docs/chat_api.md`
- 点位字典来源：`dict/`（**只读**，禁止在运行期改写）
- 阈值 / 规范限来源：`conf/cc_thresholds.json`、`conf/cc_spec_limits.json`
