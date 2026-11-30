# 规范限接口 `/api/quality/specifications`

规范限（LSL / USL / target）的 CRUD 与覆盖率查询。

> **唯一可写来源是 `conf/cc_spec_limits.json`。**
> `dict/` 下的两份字典是 `mqtt_project/build_dictionary.py` 的产物，接口**不会**
> 写它，手写也会被下一次构建覆盖。

- 前缀：`/api/quality/specifications`
- 共 6 个端点
- 当前状态：以 `GET /api/quality/specifications/coverage`（或 `raw=true`）返回为准。
  配置里可能已有派生/试运行限（`sourceType=derived`、`requiresReview=true`、
  `limitClass=provisional`），**不要假设 `count=0` / 78/78 缺失**。

---

## 1. 解析顺序（`resolution_order`）

一个点位的规范限按下面顺序解析，先命中者胜：

| 顺序 | 来源 | `spec.source` | `spec.source_label` |
|---|---|---|---|
| 1 | `conf/cc_spec_limits.json` | `conf_spec_limits` | `conf/cc_spec_limits.json（工艺确认）` |
| 2 | `dict/` 里的点位字典（只读产物） | `point_dictionary` | 字典来源 |
| 3 | 点位覆盖配置 | `point_override` | — |
| 4 | 都没有 | `missing` | `未配置` |

`source = "missing"` 时 `has_spec = false`，能力指数不可计算（这是**正常业务态**，
不是错误）。

---

## 2. `GET /api/quality/specifications` — 列表（分页）

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `device` | str | — | 按设备过滤 |
| `param` | str | — | 按点位过滤 |
| `field` | str | — | 按字段名过滤 |
| `enabled_only` | bool | `false` | 只要 `enabled=true` 的 |
| `keyword` | str | — | 模糊匹配 key / 备注 |
| `page` | int | `1` | ≥1 |
| `page_size` | int | `50` | 1–500 |
| `bucket` | str | — | 多桶场景下的分桶名 |

```json
{"success":true,
 "items":[{"key":"SP-YZ-JQ0648|FEED_RATE","device_id":"SP-YZ-JQ0648",
           "param":"FEED_RATE","lsl":50.0,"usl":900.0,"target":240.0,
           "unit":"mm/s","sourceType":"engineering","requiresReview":false,
           "enabled":true,"remark":"doc probe","updatedBy":"api",
           "materialBatch":null,"drawingNo":null,"has_spec":true,
           "metric_field":"FEED_RATE"}],
 "total":1,"page":1,"page_size":5,
 "note":"只列出 conf/cc_spec_limits.json 里**显式配置**的条目；由 device_dictionary 推送的限值不在其中（用详情端点看解析结果）。"}
```

空库时：

```json
{"success":true,"items":[],"total":0,"page":1,"page_size":2,
 "note":"只列出 conf/cc_spec_limits.json 里**显式配置**的条目；..."}
```

> `items[]` 里的字段名是**配置文件的原始写法**（驼峰：`sourceType` /
> `requiresReview` / `updatedBy` / `materialBatch` / `drawingNo`），
> 与详情端点的解析结果（`source` / `requires_review` / `updated_at`）不同名。

---

## 3. `POST /api/quality/specifications` — 新建

Body（`device_id` 与 `metric_field` 必填，其余可选）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `device_id` / `deviceId` | str | **必填** |
| `metric_field` / `param` / `paramCode` | str | **必填** |
| `lsl` / `usl` | float | 下限 / 上限，至少给一个 |
| `target` | float | 目标值，用于 Cpm |
| `unit` | str | 单位（如 `mm/s`） |
| `sourceType` | str | `manual` / `drawing` / `standard` / `derived` / `customer` |
| `requiresReview` | bool | 是否待工艺复核 |
| `enabled` | bool | 默认 `true` |
| `remark` / `drawingNo` / `materialBatch` | str | 追溯信息 |
| `updatedBy` | str | 操作人（服务端会覆写成 `api`） |

成功：

```json
{"success":true,"created":true,"key":"SP-YZ-JQ0648|FEED_RATE",
 "spec":{"device_id":"SP-YZ-JQ0648","param":"FEED_RATE",
         "key":"SP-YZ-JQ0648|FEED_RATE",
         "lsl":50.0,"usl":900.0,"target":240.0,"unit":"mm/s",
         "source":"conf_spec_limits","source_label":"conf/cc_spec_limits.json（工艺确认）",
         "enabled":true,"has_spec":true,"has_target":true,"requires_review":false,
         "remark":"doc probe","drawing_no":null,
         "updated_at":"2026-11-04 12:58:29","updated_by":"api","note":null}}
```

失败：

| HTTP | `error` | message |
|---|---|---|
| 422 | `bad_argument` | `device_id 与 metric_field 必填` |
| 404 | `unknown_param` / `unknown_device` | `设备 X 下没有点位 Y；可选：[...]`（**不允许给不存在的点位建规范限**） |
| 409 | `spec_conflict` | `规范限已存在：X|Y，请用 PUT 更新` |

---

## 4. `GET /api/quality/specifications/{device_id}/{metric_field}` — 单点位（含字典回落）

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `raw` | bool | `false` | `true` = 只返回 `conf` 里的**落盘原值**，不回落字典 |
| `bucket` | str | — | 分桶名 |

默认（`raw=false`）返回**解析后**的结果：

```json
{"success":true,"device_id":"SP-YZ-JQ0648","param":"FEED_RATE",
 "metric_field":"FEED_RATE",
 "spec":{"device_id":"SP-YZ-JQ0648","param":"FEED_RATE","key":"SP-YZ-JQ0648|FEED_RATE",
         "lsl":null,"usl":null,"target":null,"unit":null,
         "source":"missing","source_label":"未配置","enabled":true,
         "has_spec":false,"has_target":false,"requires_review":true,
         "remark":null,"drawing_no":null,"updated_at":null,"updated_by":null,
         "note":"该点位没有规范限（LSL/USL），过程能力指数不可计算。请在 conf/cc_spec_limits.json 中配置后重算；不要用实测分布反推的参考限冒充规范限。"},
 "has_spec":false,"cpk_computable":false,
 "note":"该点位没有规范限（LSL/USL），过程能力指数不可计算。..."}
```

`raw=true`：

```json
{"success":true,"device_id":"SP-YZ-JQ0648","param":"FEED_RATE",
 "metric_field":"FEED_RATE",
 "spec":{"lsl":50.0,"usl":950.0,"target":240.0,"unit":"mm/s",
         "sourceType":"engineering","requiresReview":false,"remark":"doc probe",
         "deviceId":"SP-YZ-JQ0648","paramCode":"FEED_RATE","enabled":false,
         "updatedAt":"2026-11-04 12:58:29","updatedBy":"api"},
 "configured":true}
```

> `raw=false` 与 `raw=true` 可能给出**相反**的结论：`enabled=false` 的条目在默认
> 视图里会回落到下一个来源（通常是 `missing`），而 `raw=true` 能看到它确实存在。
> 排查「我明明配了为什么还是 spec_missing」时，先看 `raw=true` + `enabled`。

---

## 5. `PUT /api/quality/specifications/{device_id}/{metric_field}` — 局部更新

Body 同上（只传要改的字段）。

**只能更新已存在的条目**：不存在时返回

```json
{"detail":{"error":"spec_error","message":"规范限不存在：SP-YZ-JQ0648|FEED_RATE"}}
```

（HTTP 404）——新增请用 `POST`。

成功返回：

```json
{"success":true,"created":false,"key":"SP-YZ-JQ0648|FEED_RATE",
 "spec":{ ...生效后的规范限（与 GET 默认视图同口径）... }}
```

> ⚠️ `spec` 是**生效后**的解析结果，不是落盘原值。上例中同时改成了
> `enabled:false`，于是 `spec` 变成 `source:"missing"`、`has_spec:false` ——
> 数据没丢，只是「停用」了。要看原值用 `GET ...?raw=true`。

---

## 6. `DELETE /api/quality/specifications/{device_id}/{metric_field}` — 幂等删除

| 参数 | 类型 | 说明 |
|---|---|---|
| `bucket` | str | 分桶名 |

```json
{"success":true,"key":"SP-YZ-JQ0648|FEED_RATE","deleted":true}
{"success":true,"key":"SP-YZ-JQ0648|FEED_RATE","deleted":false}
```

`deleted:false` 表示本来就不存在——**仍然 200**，可以安全重试。
删除不校验点位是否存在（已删的点位也能清残留）。

---

## 7. `GET /api/quality/specifications/meta/{device_id}` — 覆盖率

```json
{"success":true,"device_id":"SP-YZ-JQ0648","device_name":"加工中心",
 "point_count":8,"configured_count":0,"missing_count":8,"coverage":0.0,
 "configured":[],
 "missing":[{"param":"A_AXIS_LOAD","metric_field":"A_AXIS_LOAD",
             "param_name":"A轴负载百分比","unit":null,
             "lsl":null,"usl":null,"target":null,
             "source":"missing","source_label":"未配置","requires_review":true}],
 "note":"missing 里的点位能算 SPC（控制图只需要过程自身数据），但不能算 Cp/Cpk（需要规范限）。"}
```

`coverage = configured_count / point_count`（此处分母是**该设备的全部点位**；
整线覆盖率见 `GET /api/quality/overview`，分母是可分析点位数）。

---

## 8. 配置文件格式

`conf/cc_spec_limits.json`：

```json
{
  "_meta": {
    "version": "1.0.0",
    "description": "规范限（LSL/USL/Target）唯一可写来源。键 = \"设备号|点位编码\"。由 /api/quality/specifications 接口或工艺工程师手工维护；dict/ 下的字典是采集侧事实，不在这里改。",
    "unit_convention": "与点位单位一致；未确认单位时请留 null，不要猜。",
    "grading": {"cpk_excellent": 1.67, "cpk_good": 1.33, "cpk_marginal": 1.0,
                "note": "cmk 验收另加 1.67 门槛"},
    "updatedAt": "2026-11-04 13:04:12",
    "revision": 23,
    "updatedBy": "project-init"
  },
  "specs": {
    "SP-YZ-JQ0648|FEED_RATE": {
      "deviceId": "SP-YZ-JQ0648",
      "paramCode": "FEED_RATE",
      "lsl": 50.0,
      "usl": 900.0,
      "target": 240.0,
      "unit": "mm/s",
      "sourceType": "engineering",
      "requiresReview": false,
      "enabled": true,
      "remark": "doc probe",
      "updatedAt": "2026-11-04 12:58:29",
      "updatedBy": "api"
    }
  }
}
```

约定：

- 文件只有两个顶层键：`_meta`（元信息）与 `specs`（条目）。**`revision` /
  `updated_at` 在 `_meta` 里，不是顶层**。
- `specs` 的 key 固定为 `"{deviceId}|{paramCode}"`。
- `_meta.revision` 每次写文件 +1；`GET /api/quality/storage` 会回显当前值，
  可用于前端缓存失效。
- 文件由服务端原子写（临时文件 + `os.replace`），并发写由进程内锁串行化。
- **不要手工编辑后不重启就期待生效**：读取有缓存，写接口会刷新缓存。
- 单位没确认就留 `null`（对应 `_meta.unit_convention`），接口会显示
  `unit.display = "unit-unconfirmed"`，不会拿错单位去算 CPK。

---

## 9. 错误码汇总

| HTTP | `error` | 触发条件 |
|---|---|---|
| 404 | `unknown_device` / `unknown_param` | 点位/设备不在字典里 |
| 404 | `spec_error` | PUT 目标不存在 |
| 409 | `spec_conflict` | POST 目标已存在 |
| 422 | `bad_argument` | 缺 `device_id` / `metric_field`；或 FastAPI 校验失败 |
| 500 | `internal_error` | 文件不可写等（`storage.spec.writable=false` 时应先修权限） |

---

## 10. 相关接口

- 能力指数（消费规范限）：`api_docs/capability_api.md`
- SPC 控制图（**不需要**规范限）：`api_docs/quality_spc_api.md`
- 落库概况（含规范限文件元信息）：`GET /api/quality/storage`
- 时序底座：`api_docs/ts_api.md`
