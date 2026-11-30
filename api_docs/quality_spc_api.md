# SPC 控制图接口 `/api/quality/spc/*`

个体值-移动极差（I-MR）、稳健图、残差图与 X̄-R 图的控制限计算、判异规则与
快照历史。**SPC 只需要过程自身数据**——没有规范限也能算，这跟 Cp/Cpk 不同。

- 前缀：`/api/quality`
- 共 7 个端点
- 统计口径实现只有一份：`skills/cc-spc/scripts/_spc.py`
- 判异规则实现只有一份：`quality_control/spc_rule_engine.py`（阈值来自 `conf/cc_thresholds.json`）

---

## 1. 通用参数

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `chart_type` | str | `individual` | `individual`（I-MR/稳健/残差自动选）或 `xbar-r`；`I-MR` / `imr` / `xbar_r` / `均值极差` 等写法都会被归一化 |
| `k` | float | 阈值配置的 `suggested_k`（3.0） | 控制限的 σ 倍数 |
| `start` / `end` | str | 数据真实范围 | 见 `ts_api.md` §1.1；纯日期 `end` 自动补 `23:59:59` |
| `save` | bool | `false` | 是否把本次结果写 `cc_spc_limits` |
| `with_violations` | bool | `true` | 是否返回逐段判异明细 `violations[]` |
| `source` | str | `live` | `live` 现算 / `db` 读最近一次快照 |

### 图型自动选择（`kind`）

不传 `chart_type` 时由 `_spc.chart_for()` 决定，返回体里用 `kind` + `label` +
`chart_reason` 说明选了哪种：

| `kind` | `sigma_method` | `limits_space` | 触发条件 |
|---|---|---|---|
| `imr` | `moving_range` | `original` | 默认（过程近似独立、单峰） |
| `robust` | `robust_mad` | `original` | 分布双峰 / 强自相关，均值±3σ 会误判合法样本 |
| `residual` | `residual_local` | **`residual`** | 序列强自相关，需先做局部残差化 |
| `xbar-r` | `range_A2_D2` | `original` | 显式指定 `chart_type=xbar-r` 且子组数够 |

> ⚠️ **`limits_space` 必须一起返回给前端**：`residual` 时控制限作用在
> **残差**上，图上画的原始值点与限值不在同一个坐标空间，直接叠画会得到
> 错误的超限判断。

---

## 2. `GET /api/quality/spc/rules` — 判异规则清单

无参数。

```json
{"success":true,
 "we_rules":[
  {"id":"WE1","label":"1 点超出 3σ（失控点）","enabled":true,
   "config":{"id":"WE1","name":"1 点超出 3σ","enabled":true,"k":3.0,
             "_doc":"唯一默认启用。只依赖单点与限值的关系，对自相关最不敏感。"}},
  {"id":"WE2","label":"连续 9 点位于中心线同侧","enabled":false,
   "config":{"id":"WE2","name":"连续 9 点在中心线同侧","enabled":false,"n":9,
             "_doc":"默认关闭：序列 lag-1 自相关 0.62~0.98，9 点同侧几乎必然发生。实测 PW_T_CYC 残差图 350 点触发 29 段、AT_P_NACC_A1 26252 点触发 2751 段。..."}},
  "...": "WE3-WE8"],
 "tier_rules":[
  {"alarm_type":"yellow_2sigma_2","rule_index":9,"tier":"yellow",
   "tier_label":"黄灯","severity":"warning","enabled":false},
  {"alarm_type":"yellow_trend_7","rule_index":10,"tier":"yellow",
   "tier_label":"黄灯","severity":"warning","enabled":false},
  {"alarm_type":"red_3sigma_3","rule_index":11,"tier":"red",
   "tier_label":"红灯","severity":"severe","enabled":true},
  {"alarm_type":"red_run_8","rule_index":12,"tier":"red",
   "tier_label":"红灯","severity":"severe","enabled":false}],
 "note":"WE1–WE8 由 conf/cc_thresholds.json → spc.rules 控制；黄灯/红灯由 spc.tier_rules.enabled 控制。两者都可在配置文件里改。"}
```

**只有 WE1 与红灯规则 `red_3sigma_3` 默认启用**，其余规则在该数据集的强自相关下
必然大规模误报，需要时用 `skills/cc-spc/scripts/spc_rules.py --all` 打开并自行承担误报。

---

## 3. `GET /api/quality/spc/describe/{device_id}/{metric_field}` — 点位准备度

| 参数 | 类型 | 说明 |
|---|---|---|
| `device_id` / `metric_field` | str | 必填 |

不建控制图，只回答「这个点位能不能做 SPC」：

```json
{"success":true,"device_id":"SP-YZ-JQ0648","param":"FEED_RATE",
 "readiness":{"device_id":"SP-YZ-JQ0648","param":"FEED_RATE",
   "param_name":"当前进给速度","data_type":"ANALOG","value_mode":"event_driven",
   "n":10857,
   "stats":{"min":0.0,"max":1916.167,"mean":204.146,"std":298.374,"cv":1.4616,
            "median":87.95,"p50":87.95,"p95":682.2333,"iqr":...,"range":1916.167,
            "distinct":4644},
   "guard":{"skip":false,"code":"ok","reason":"","hint":"","samples":10857},
   "analyzable":true,
   "limits":{"lsl":null,"usl":null,"target":null,"source":"pending",
             "has_spec":false,"has_target":false},
   "unit":{"value":null,"candidate":"m/s","source":"pending","display":"unit-unconfirmed"},
   "pipeline_info":{"profile":"spc","raw_count":11493,"kept":10857,
                    "dup_removed":636,"note":"...","detail":{...}}},
 "stats":{...同 readiness.stats...},
 "guard":{...同 readiness.guard...},
 "min_subgroups":20,"analyzable":true,"points_available":true,
 "note":"..."}
```

> `stats` / `guard` 在 `readiness` 内外各出现一次（外层是为了少写一层嵌套的便利字段，
> 内容完全一致）。

---

## 4. `GET /api/quality/spc/control-limits/{device_id}/{metric_field}`

默认现算，`source=db` 读快照。

### 现算（`source=live`）

真实返回（节选，`FEED_RATE` 全天）：

```json
{"success":true,"source":"live",
 "device_id":"SP-YZ-JQ0648","param":"FEED_RATE","param_name":"当前进给速度",
 "unit":{"value":null,"candidate":"m/s","source":"pending","display":"unit-unconfirmed"},
 "chart_type":"individual","k":3.0,"min_subgroups":20,
 "n":10857,"raw_count":11493,"removed_count":636,
 "pipeline_info":{...},"prep_note":"未做冻结裁剪（原始 11493 个读数）；压掉 636 个连续重复上报……",
 "start":"2026-08-01 00:00:01","stop":"2026-08-01 23:58:16",
 "status":"ok","chart_type_out":"individual",
 "kind":"robust","label":"稳健图（中位数 ± k×稳健σ）",
 "cl":87.95,"ucl":974.2064210084916,"lcl":-798.3064210084915,
 "sigma":295.41880700283053,"sigma_method":"robust_mad","subgroup_size":1,
 "ucl_2sigma":678.7876140056611,"lcl_2sigma":-502.8876140056611,
 "chart_reason":"分布双峰（峰在 39.92 / 439.1，谷底占比 30%）：均值±3σ 会把谷里的合法样本判成异常，改用稳健限",
 "autocorr1":-0.20568737993512248,"autocorr_warn":0.5,
 "points":[{"ms":1785513601001,"value":0.0,"time":"2026-08-01 00:00:01"}],
 "violations":[{"rule":"WE1","name":"1 点超出 3σ","startMs":1785567478001,
                "endMs":1785567478001,"hitCount":1,
                "detail":"1 点超出 3σ（最大偏离 4.69σ）","idx":[7423],
                "rule_label":"1 点超出 3σ（失控点）"}],
 "summary":[{"rule":"WE1","name":"1 点超出 3σ","count":384,"hits":384,
             "firstMs":1785513688000,"lastMs":1785599827000,
             "rule_label":"1 点超出 3σ（失控点）"}],
 "tier_summary":{"yellow":0,"red":0,"enabled_rules":["red_3sigma_3"]},
 "density":0.03536888643271622,
 "verdict":{"density":0.03536888643271622,"verdict":"有异常段",
            "text":"3.5% 的点被判据命中，共 384 段；按规则逐段核对工艺侧事件。"},
 "overall_severity":"severe","violation_count":384,"hit_count":384,
 "limits_space":"original"}
```

### 关键字段

| 字段 | 说明 |
|---|---|
| `status` | `ok` / `insufficient_samples` |
| `kind` / `label` / `chart_reason` | 实际用的图型 + 选择理由（**务必展示**） |
| `cl` / `ucl` / `lcl` | 中心线与控制限（`limits_space` 指示作用空间） |
| `sigma` / `sigma_method` | 稳健 σ 与算法（`moving_range`/`robust_mad`/`residual_local`/`range_A2_D2`） |
| `ucl_2sigma` / `lcl_2sigma` | 2σ 内限，供 WE5/WE6 类规则与前端分区着色 |
| `n` / `raw_count` / `removed_count` | 清洗后样本数 / 原始读数 / 被压并的重复读数 |
| `points[]` | `{ms, value, time}`，直接画图 |
| `violations[]` | 逐段判异（`startMs`/`endMs`/`hitCount`/`idx`/`detail`） |
| `summary[]` | 按规则聚合的命中数 |
| `tier_summary` | 两级业务预警的 `yellow`/`red` 计数 + 启用规则 |
| `verdict` / `overall_severity` | 面向业务的一句话结论（`normal`/`有异常段`…） |
| `limits_space` | `original` = 原始值空间；`residual` = 残差空间 |

### 读快照（`source=db`）

```json
{"success":true,"source":"db","device_id":"SP-YZ-JQ0648","param":"FEED_RATE",
 "metric_field":"FEED_RATE","limits":{...cc_spc_limits 行...},
 "limits_space":"original",
 "note":"落库快照只保留数值；points/violations 请用 /spc/chart-data 现算。"}
```

无快照 → `404 no_snapshot`：
`{"detail":{"error":"no_snapshot","message":"SP-YZ-JQ0648|FEED_RATE 还没有落库的控制限快照；用 source=live 现算，或加 save=true 落库。"}}`

`save=true` 且 `status=ok` 且 `sigma > 0` 时返回体多一个 `saved`：

```json
{"saved":{"success":true,"saved":true,"id":12}}
```

两种不落库的情况（行为预期，不是 bug）：

```json
{"saved":{"success":false,"saved":false,"reason":"status=insufficient_samples，未落库"}}
{"saved":{"success":false,"saved":false,"reason":"σ=0，控制限无意义，未落库"}}
```

---

## 5. `GET /api/quality/spc/chart-data/{device_id}/{metric_field}` — 作图数据

参数同 §4，但**不接受** `source` / `save` / `with_violations`。

返回字段与 `source=live` 完全一致，只是**不含** `violations[]` 明细
（`summary` / `verdict` 仍在），体积小很多，适合前端频繁轮询。

---

## 6. `POST /api/quality/spc/calculate/{device_id}/{metric_field}` — 现算 + 判异

参数同 §4（`with_violations` 固定 `true`、`source` 不适用）。

```json
{"success":true,"source":"live","...": "同 §4 现算返回",
 "limits_space":"original"}
```

`save=true` 时同样附 `saved`。

---

## 7. `GET /api/quality/spc/history/{device_id}/{metric_field}` — 快照历史

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `chart_type` | str | 全部 | 过滤图型 |
| `limit` | int | `30`（1–365） | 最近多少条 |

```json
{"success":true,"device_id":"SP-YZ-JQ0648","param":"FEED_RATE",
 "metric_field":"FEED_RATE","count":0,"items":[],
 "note":"每次 save=true 或调度计算都会留一条；按计算时间倒序。"}
```

---

## 8. 统计口径（重要）

所有数值都来自 `skills/cc-spc/scripts/_spc.py`，接口层不做二次计算。
数据准备三件套（`profile=spc` 默认开启）：

1. **冻结前缀裁剪**：压铸 13 个工艺点有 10 个从 00:00 到 09:39–09:56 恒定不动，
   不裁会把 n 虚增 10%~61%，中位数直接变成冻结值。
2. **长读数剔除**：循环时间点位里的停机累计值（几千秒）会把均值和 σ 拉爆。
3. **重复上报压并**：采样快于过程变化，同一读数被连续上报多次，
   移动极差大面积归零，稳健 σ 无法估计（`FEED_RATE` 全天压掉 636 个）。

`pipeline_info` 逐项回显做了什么、为什么做，前端可以原样展示
`prep_note`，让用户知道数字是清洗后还是原始口径。

---

## 9. 判异规则一览

| ID | 名称 | 默认 | 说明 |
|---|---|---|---|
| WE1 | 1 点超出 3σ（失控点） | ✅ 启用 | 只依赖单点与限值关系，对自相关最不敏感 |
| WE2 | 连续 9 点在中心线同侧 | ❌ | 强自相关下几乎必然触发 |
| WE3 | 连续 6 点单调递增/递减 | ❌ | 平台+跳变序列的爬坡段天然单调 |
| WE4 | 连续 14 点上下交替 | ❌ | — |
| WE5 | 连续 3 点中 2 点超出同侧 2σ | ❌ | 窗口最短、最易饱和 |
| WE6 | 连续 5 点中 4 点超出同侧 1σ | ❌ | — |
| WE7 | 连续 15 点落在 ±1σ 内（过于整齐） | ❌ | 分层/数据造假嫌疑 |
| WE8 | 连续 8 点落在 ±1σ 外 | ❌ | 分层/混合分布嫌疑 |
| 9 / 10 | `yellow_2sigma_2` / `yellow_trend_7` | ❌ 黄灯 | `tier_summary.yellow` |
| 11 / 12 | `red_3sigma_3` / `red_run_8` | 仅 `red_3sigma_3` ✅ 红灯 | `tier_summary.red` |

---

## 10. 错误码

| HTTP | `error` | 触发条件 |
|---|---|---|
| 400 | `bad_time_range` | `start >= end`、时间格式非法 |
| 404 | `unknown_device` / `unknown_param` | 字典里没有 |
| 404 | `no_snapshot` | `source=db` 但没有落库快照 |
| 500 | `internal_error` | 兜底（验收要求 0 次） |

---

## 11. 相关接口

- 时序底座：`api_docs/ts_api.md`
- 能力指数（Cp/Cpk）：`api_docs/capability_api.md`
- 规范限 CRUD：`api_docs/spec_limits_api.md`
