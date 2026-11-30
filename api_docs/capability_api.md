# 过程能力指数接口 `/api/quality/capability/*`

Cp / Cpk / Pp / Ppk / Cpm 的现算与快照读取，附带**诚实性约束**
（bimodal / 自相关前置检验）与「无规范限时的软失败」。

- 前缀：`/api/quality`
- 共 6 个能力相关端点 + `/overview` + `/storage`
- 规范限来源：`conf/cc_spec_limits.json`（唯一可写），`dict/` 只读回落
- 判定阈值：`excellent 1.67` / `qualified 1.33` / `marginal 1.0`

---

## 0. 最重要的一条：没有规范限就不算 CPK

`POST /capability/calculate` 与 `GET /capability/index?calculate=1` 在点位没有
`LSL/USL` 时**不会报错**，而是返回 HTTP 200 + `status: "spec_missing"`：

```json
{ "success": true, "calculated_ok": false, "status": "spec_missing",
  "cpk_value": null, "cp_value": null, ..., "reference_only": true,
  "suggested_limits": { ... }, "note": "未配置规范限（LSL/USL），CPK/CMK 不可计算。..." }
```

`suggested_limits` 里的限值是**由实测分布反推的参考限**，只能用于过程监控，
**不得**当作规范限写回、也不得据此计算 Cpk（`disclaimer` 字段已写明）。
当前规范限状态以 `conf/cc_spec_limits.json` 和接口返回为准：配置里可能已有派生/试运行限
（`sourceType=derived`、`requiresReview=true`、`limitClass=provisional`），
此时接口可能返回 `status="ok"`，但只能按「算术结果（试运行限，不可用于合格判定）」解释；
没有可用限的点位仍返回 `spec_missing`。不要假设「78/78 全部缺失」。

---

## 1. 通用参数

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `index_type` | str | `CPK` | `CPK` / `CMK`（大小写不敏感） |
| `phase` | str | `production` | `production` 量产 / `commissioning` 试产 |
| `window` | str | `-30d` | 相对窗口，仅在未传 `start`/`end` 时生效 |
| `start` / `end` | str | — | 绝对窗口，优先级高于 `window`；纯日期见 `ts_api.md` §1.1 |
| `persist` | bool | `true` | `true` 时写入 `quality_capability_snapshot` 表 |

**CPK 与 CMK 的区别**：

| | CPK（`phase=production`） | CMK（`phase=commissioning`） |
|---|---|---|
| 最少样本 | 20 | 50 |
| 合格线 | `cpk_good = 1.33` | `cmk_acceptance = 1.67` |
| 数据口径 | `profile=spc` | `profile=spc` |
| 返回字段 | `cpk_value` 等 | 与 CPK 同字段 + `cmk_acceptance` |

> 时间窗里没有数据时不会 500，而会退化成 `window_fallback: true`
> 并给出实际用的窗口（库里只有 2026-08-01，`-30d` 一定落到这一天）。

---

## 2. `GET /api/quality/capability/index/{device_id}/{metric_field}`

默认**读快照**，`calculate=1` 才现算。

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `index_type` / `phase` / `window` / `start` / `end` | — | — | 见 §1 |
| `calculate` | bool | `false` | `true` = 现算 |
| `persist` | bool | `true` | 现算时是否落快照 |

无规范限时（真实返回，节选）：

```json
{"success":true,"calculated_ok":false,"source":"live","status":"spec_missing",
 "device_id":"SP-YZ-JQ0648","metric_field":"FEED_RATE","param":"FEED_RATE",
 "bucket":null,"index_type":"CPK","phase":"production","profile":"spc",
 "sample_size":10857,"required_sample":20,
 "cpk_value":null,"cp_value":null,"cpu_value":null,"cpl_value":null,
 "pp_value":null,"ppk_value":null,"cpm_value":null,
 "mean_value":216.1051714066538,"sigma_value":302.750993258188,
 "lsl":null,"usl":null,
 "capability_level":"unknown","level_label":"未计算","grade":null,
 "spec_source":null,"reference_only":true,
 "window_start":"2026-08-01 00:00:01","window_end":"2026-08-01 23:58:16",
 "window_fallback":false,"record_id":null,
 "suggested_limits":{"k":3.0,
   "classic":{"center":216.1051714066538,"sigma":302.750993258188,
              "lower":-692.1478083679102,"upper":1124.3581511812179},
   "robust":{"center":87.95,"sigma":295.41880700283053,
             "lower":-798.3064210084915,"upper":974.2064210084916},
   "spread":{"center":87.95,"sigma":130.39467,
             "lower":-303.23400999999996,"upper":479.13400999999993},
   "empirical":{"p0_135":0.0,"p50":87.95,"p99_865":1619.31722},
   "disclaimer":"建议限由实测数据反推，仅用于过程监控参考；不得写入字典的 lsl/usl 字段，也不得据此计算 Cpk。"},
 "caveats":[],"confidence":null,"checks":{},
 "param_name":"当前进给速度",
 "unit":{"value":null,"candidate":"m/s","source":"pending","display":"unit-unconfirmed"},
 "value_mode":"event_driven",
 "spec":{...},
 "spec_has_spec":false,
 "pipeline_info":{...}}
```

有规范限时（临时写入 `lsl=50 / usl=900` 后的真实返回）：

```json
{"status":"ok",
 "cpk_value":0.18288425703583433,"cp_value":0.4679313026922175,
 "cpu_value":0.7529783483486007,"cpl_value":0.18288425703583433,
 "pp_value":0.4679313026922175,"ppk_value":0.18288425703583433,
 "cpm_value":0.355631443835562,
 "mean_value":216.1051714066538,"sigma_value":302.750993258188,
 "lsl":50.0,"usl":900.0,
 "capability_level":"unqualified","level_label":"不足","grade":"不足",
 "spec_source":"conf","reference_only":false,
 "caveats":[{"code":"bimodal",
   "text":"样本呈双峰（两峰间谷底只有较小峰的 30%），Cp/Cpk 假设单一正态总体，双峰数据算出的指数无工艺意义。应先分层（按模次/班次/批次拆开）再分别计算。"}],
 "confidence":"low",
 "checks":{"modality":{"bimodal":true,"reason":"两峰间谷底只有较小峰的 30%",
                       "peaks":[{"center":39.92014583333333,"count":5374,"share":0.49498},
                                {"center":439.1216041666666,"count":1708,"share":0.15732}],
                       "troughRatio":0.29859,"troughCount":510,
                       "bins":24,"binWidth":79.84029166666666},
           "autocorr1":-0.20568737993512248,"autocorr_warn":0.5},
 "note":"CPK 基于 10857 个 spc 口径样本；规范限来源 conf/cc_spec_limits.json（工艺确认）；判级 不足（unqualified）。 注意：该点位有 1 项前提不满足（bimodal），以上指数只是算术结果，不能当能力结论用。",
 "required_sample":20,"sample_size":10857}
```

### 字段语义

| 字段 | 说明 |
|---|---|
| `cpk_value` | min(CPU, CPL)，**主指标** |
| `cp_value` | 双侧能力，不考虑中心偏移 |
| `cpu_value` / `cpl_value` | 上/下单侧 |
| `pp_value` / `ppk_value` | 长期（性能）指数，σ 用整体标准差 |
| `cpm_value` | Taguchi 指数，带入 `target`（未配置 target 时为 `null`） |
| `capability_level` | `excellent` / `qualified` / `marginal` / `unqualified` / `unknown` |
| `level_label` / `grade` | 中文标签（`优秀`/`合格`/`临界`/`不足`/`未计算`） |
| `reference_only` | `true` = 限值是参考限，不可当结论 |
| `caveats[]` | 前提不满足清单（`bimodal` / `autocorr` / `nonnormal`…） |
| `confidence` | `high` / `medium` / `low`；有 caveat 时必为 `low` |
| `checks` | 前置检验明细（`modality` 双峰检验、`autocorr1` lag-1 自相关） |

> ⚠️ **诚实性规则**：`caveats` 非空时 `confidence` 一定降为 `low`，
> `note` 里会明说「以上指数只是算术结果，不能当能力结论用」。
> 前端不要只显示 CPK 数字，必须把 `caveats` 一起展示。

---

## 3. `POST /api/quality/capability/calculate/{device_id}/{metric_field}`

现算，不读快照。参数同 §1，另加：

| 参数 | 类型 | 说明 |
|---|---|---|
| `material_batch` | str | 料号/批次，写入快照用于追溯 |
| `operator_id` | str | 操作人，写入快照 |

CMK 的真实返回（节选）：

```json
{"index_type":"CMK","phase":"commissioning","status":"ok",
 "cpk_value":0.18288425703583433,"cp_value":0.4679313026922175,
 "capability_level":"unqualified","level_label":"不足","grade":"不足",
 "cmk_acceptance":1.67,"required_sample":50,
 "checks":{"modality":{"bimodal":true,...},"autocorr1":-0.2057,"autocorr_warn":0.5},
 "note":"CMK 基于 10857 个 spc 口径样本；...；判级 不足（unqualified）。 注意：该点位有 1 项前提不满足（bimodal），以上指数只是算术结果，不能当能力结论用。"}
```

`persist=true` 时额外返回 `record_id`，并可在 `GET /capability/index`
（不带 `calculate`）直接读回。

---

## 4. `POST /api/quality/capability/calculate-all` — 批量

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `device` | str | 全部 | 限定设备 |
| `index_type` / `phase` | str | `CPK` / `production` | 见 §1 |
| `window` | str | `-30d` | 相对窗口 |
| `persist` | bool | `true` | 是否落快照 |
| `limit` | int | `200`（1–1000） | 最多算多少个点位 |

**只扫「已配置且 enabled 的规范限」点位**，所以当前返回 `total: 0`：

```json
{"success":true,"index_type":"CPK","phase":"production","window":"-30d",
 "total":0,"ok":0,"spec_missing":0,"insufficient":0,"not_analyzable":0,"error":0,
 "items":[],"elapsed_sec":0.0,
 "note":"只对 conf/cc_spec_limits.json 里已配置且 enabled 的点位做批量计算；先录入规范限再来跑。"}
```

统计位含义：`ok` 算成 / `spec_missing` 缺规范限 / `insufficient` 样本不足 /
`not_analyzable` 点位不可统计（`guard.skip`）/ `error` 计算异常。**断言验收时
`error` 必须为 0**。

---

## 5. `GET /api/quality/capability/trend/{device_id}/{metric_field}` — 趋势

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `index_type` / `phase` / `start` / `end` | — | — | 见 §1 |
| `limit` | int | `90`（1–3650） | 最多取多少个快照点 |

```json
{"success":true,"status":"insufficient_history","device_id":"SP-YZ-JQ0648",
 "param":"FEED_RATE","metric_field":"FEED_RATE","index_type":"CPK","count":0,
 "thresholds":{"excellent":1.67,"qualified":1.33,"marginal":1.0},
 "points":[],"note":"只有 0 条 CPK 快照，画不出趋势。趋势至少需要 2 个不同时点的计算 —— 本项目时序库目前只有单日数据，请先多次 calculate 累积快照，或改看 /capability/distribution。"}
```

`status` 取值：`ok`（`points[]` 有数据）/ `insufficient_history`（<2 个快照）。

---

## 6. `GET /api/quality/capability/distribution/{device_id}/{metric_field}` — 直方图

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `window` / `start` / `end` | — | — | 见 §1 |
| `bins` | int | 自动（≈√n，上限 60） | 分箱数，**取值范围 2–200**，越界为 422 |

```json
{"success":true,"device_id":"SP-YZ-JQ0648","param":"FEED_RATE",
 "metric_field":"FEED_RATE","n":10857,"status":"ok",
 "histogram":{"edges":[0.0,95.808,191.617,...,1916.167],
              "counts":[5480,694,919,...],"centers":[...],
              "bin_width":95.80834999999999},
 "fit":{"mu":216.1051714066538,"sigma":302.750993258188,
        "pdf":[[-994.8988,4.42e-07],...]}}
```

`fit.pdf` 是 `[x, y]` 点对，用于前端直接画正态曲线；`status` 与能力指数同口径
（`ok` / `spec_missing` / `insufficient`）。**画图不受 `spec_missing` 影响**。

---

## 7. `GET /api/quality/capability/dashboard` — 看板

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `device` | str | 全部 | 限定设备 |
| `index_type` | str | `CPK` | — |
| `phase` | str | `null` | 为空表示不限阶段 |
| `include_missing` | bool | `true` | 是否带 `pending[]` 待算清单 |

```json
{"success":true,"index_type":"CPK","phase":null,"count":0,"items":[],
 "pending":[{"device_id":"SP-YZ-JQ0443","param":"PW_T_CYC",
             "metric_field":"PW_T_CYC","has_spec":false,"reason":"spec_missing"}]}
```

`items` = 已落库快照，`pending` = 能算但因 `reason` 没算的点位
（`spec_missing` / `insufficient` / `not_analyzable`）。

---

## 8. `GET /api/quality/overview` — 整线质量概览

| 参数 | 类型 | 说明 |
|---|---|---|
| `device` | str | 限定设备 |

```json
{"success":true,
 "line":{"lineCode":"CC-DIECAST","lineName":"长城汽车压铸车间",...},
 "device_count":4,"point_count":78,"analyzable_point_count":22,
 "spec_configured":0,"spec_coverage":0.0,
 "devices":[{"device_id":"SP-YZ-JQ0443","device_name":"11#布勒压铸机",
             "kind":"die_casting_machine","point_count":59,
             "analyzable_point_count":13,"spec_configured":0,"spec_coverage":0.0}],
 "capability_snapshot_count":0,
 "note":"point_count 是字典里的**全部**点位；analyzable_point_count 是其中能进 SPC/能力分析的数值点位（筛除计数器、枚举、只写不读的位）。spec_coverage 的分母用后者 —— 拿不可分析的点位去要求规范限没意义。"}
```

> `spec_coverage` 的**分母是可分析点位数**（22），不是 78。清洗机没有可分析
> 点位，所以它的 `spec_coverage` 为 `null` 而不是 0。

---

## 9. `GET /api/quality/storage` — 落库概况

```json
{"success":true,
 "storage":{"bucket":"changcheng_line_ts",
            "tables":{"cc_capability_index":0,"cc_spc_limits":0},
            "specs":{"count":0},"ok":true},
 "spec":{"path":"/root/projects/changcheng_project/conf/cc_spec_limits.json",
         "exists":true,"writable":true,"buckets":[],
         "revision":14,"updated_at":"2026-11-04 12:55:36",
         "count":0,"with_lsl":0,"with_usl":0,"with_target":0,"devices":[],
         "source_types":["manual","drawing","standard","derived","customer"],
         "writable_fields":["lsl","usl","target","unit","sourceType",
                            "requiresReview","enabled","remark","updatedBy",
                            "materialBatch","drawingNo"],
         "resolution_order":["conf_spec_limits","point_dictionary",
                             "point_override","missing"],
         "note":"dict/ 下的两份字典是 build_dictionary.py 的产物（只读）。规范限请写本文件；写字典会被下一次构建覆盖。"},
 "note":"规范限**只**存在 conf/cc_spec_limits.json（唯一可写口）；dict/*.json 是 mqtt_project/build_dictionary.py 的生成产物，接口不会写它。能力指数与控制限快照落在 MySQL，各自保留每次计算的历史，用 trend/history 端点取。"}
```

`ok` 是 MySQL / InfluxDB / 规范限文件三者的综合健康位。
`revision` 每次写 `conf/cc_spec_limits.json` 都会 +1，可用于缓存失效判定。

---

## 10. 错误码

| HTTP | `error` | 触发条件 |
|---|---|---|
| 400 | `bad_time_range` | `start >= end`，或时间格式非法 |
| 404 | `unknown_device` / `unknown_param` | 字典里没有 |
| 422 | FastAPI 校验错误体 | `index_type` / `phase` 不匹配正则、`bins` / `limit` 越界 |
| 500 | `internal_error` | 兜底（正常业务不该出现，验收要求 0 次） |

> ⚠️ 枚举类型的非法值是 **FastAPI 的 422**（`{"detail":[{"type":"string_pattern_mismatch",...}]}`），
> 不是 400。前端判断失败时要同时接受 400 和 422。

业务态错误体（400 / 404 / 500）：

```json
{"detail":{"error":"bad_time_range","message":"时间窗非法：..."}}
```

---

## 11. 判级与阈值对照

| 阈值 | 值 | 来源 |
|---|---|---|
| `excellent` | 1.67 | `conf/cc_thresholds.json` |
| `qualified` | 1.33 | 同上（`cpk_good`） |
| `marginal` | 1.0 | 同上（`cpk_marginal`） |
| `cmk_acceptance` | 1.67 | 同上 |
| 最少样本 CPK / CMK | 20 / 50 | 同上 |

判级函数只有一份实现（`quality_control/stat_utils.py`），SPC 与能力层共用。

---

## 12. 相关接口

- 时序底座：`api_docs/ts_api.md`
- SPC 控制图：`api_docs/quality_spc_api.md`
- 规范限 CRUD：`api_docs/spec_limits_api.md`
- Agent 能力分析子智能体：`api_docs/chat_api.md`（`subagent_thinking` 里的
  `capability_analysis` 走的也是这套口径）
