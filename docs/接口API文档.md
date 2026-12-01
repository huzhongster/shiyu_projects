# 江淮尊界 S800 车门装配质量分析 Agent —— 接口 API 文档

> 适用版本：v1.0.0
> 文档基准：运行实例 `http://127.0.0.1:8012` 的 `GET /openapi.json`（148 条路径 / 153 个操作）
> 目标读者：前端开发、外部系统集成方、测试与验收人员

---

## 目录

- [一、通用约定](#一通用约定)
  - [1.1 基础地址](#11-基础地址)
  - [1.2 统一响应包络](#12-统一响应包络)
  - [1.3 错误码总表](#13-错误码总表)
  - [1.4 分页约定](#14-分页约定)
  - [1.5 时间与窗口约定](#15-时间与窗口约定)
  - [1.6 缓存与 `refresh`](#16-缓存与-refresh)
  - [1.7 NULL 与空值](#17-null-与空值)
  - [1.8 鉴权与角色](#18-鉴权与角色)
  - [1.9 501 `NOT_IMPLEMENTED` 语义](#19-501-not_implemented-语义)
  - [1.10 幂等与写操作](#110-幂等与写操作)
- [二、系统接口（非 v1）](#二系统接口非-v1)
- [三、对话与问答接口](#三对话与问答接口)
- [四、业务域接口（`/api/v1`）](#四业务域接口api-v1)
  - [4.1 overview 总览](#41-overview-总览)
  - [4.2 spc 统计过程控制](#42-spc-统计过程控制)
  - [4.3 alarm 报警](#43-alarm-报警)
  - [4.4 trace 追溯](#44-trace-追溯)
  - [4.5 supplier 供应商](#45-supplier-供应商)
  - [4.6 equipment 设备](#46-equipment-设备)
  - [4.7 knowledge / graph / fmea 知识图谱](#47-knowledge--graph--fmea-知识图谱)
  - [4.8 rectify 整改闭环](#48-rectify-整改闭环)
  - [4.9 inspect 巡检](#49-inspect-巡检)
  - [4.10 iqc 来料检验](#410-iqc-来料检验)
  - [4.11 datahub 数据中台](#411-datahub-数据中台)
  - [4.12 qa 问答](#412-qa-问答)
  - [4.13 conversations 会话](#413-conversations-会话)
  - [4.14 reports 报告](#414-reports-报告)
  - [4.15 usage 用量](#415-usage-用量)
  - [4.16 release 验收](#416-release-验收)
  - [4.17 oee 就绪度](#417-oee-就绪度)
  - [4.18 kb 知识库](#418-kb-知识库)
  - [4.19 ts 时序](#419-ts-时序)
  - [4.20 ping 自检](#420-ping-自检)
- [五、附录 A：59 个 `501 NOT_IMPLEMENTED` 端点](#五附录-a59-个-501-not_implemented-端点)
- [六、附录 B：140 个 v1 端点总表](#六附录-b140-个-v1-端点总表)

---

## 一、通用约定

### 1.1 基础地址

| 项 | 值 |
|---|---|
| 服务根 | `http://<host>:8012` |
| 业务 API 前缀 | `/api/v1` |
| 系统接口 | `/health` `/meta` `/dict/{name}` `/skills` `/download` `/docs` `/redoc` `/openapi.json` |
| 对话接口 | `/chat` `/chat/stream` `/chat/health` |
| 交互式文档 | `GET /docs`（Swagger UI）、`GET /redoc`（ReDoc）、`GET /openapi.json` |
| 本地开发前端代理 | Vite dev server 把 `/api` 转发到 `http://127.0.0.1:8012` |

**所有 `/api/v1/*` 响应都使用统一包络**；`/chat*` 与 `/health` 等系统接口使用各自的专门格式（见对应章节）。

### 1.2 统一响应包络

#### 成功

```json
{
  "code": 0,
  "data": { "...": "..." },
  "message": "",
  "meta": {
    "query_ms": 12.34,
    "ts": "2026-11-12 22:30:00",
    "trace_id": "0f3b7c9a2e1d4f88",
    "cached": false,
    "timezone": "Asia/Shanghai",
    "page": 1,
    "page_size": 50,
    "total": 128,
    "pages": 3
  }
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `code` | int | `0` = 成功，非 0 见 1.3 |
| `data` | any | 业务数据。**成功与失败都必然存在此键**（失败时为 `null`） |
| `message` | string | 成功时为空串 |
| `meta.query_ms` | float | 服务端处理耗时（毫秒） |
| `meta.ts` | string | 服务端当前时间（`Asia/Shanghai`，`YYYY-MM-DD HH:MM:SS`） |
| `meta.trace_id` | string | 本次请求追踪 ID，排障时提供此值 |
| `meta.cached` | bool | 是否命中进程内缓存 |
| `meta.timezone` | string | 固定 `Asia/Shanghai` |
| `meta.page` / `page_size` / `total` / `pages` | int | **仅分页接口**出现 |

#### 失败

```json
{
  "code": 40003,
  "data": null,
  "message": "点位 P-999 不在 56 点清单内",
  "error": {
    "code": 40003,
    "symbol": "UNKNOWN_POINT",
    "message": "点位 P-999 不在 56 点清单内",
    "hint": "点位 ID 取自 GET /api/v1/spc/limits 或 GET /dict/point_dictionary",
    "detail": null
  }
}
```

| 字段 | 说明 |
|---|---|
| `code` | 与 `error.code` 相同 |
| `data` | 恒为 `null` |
| `message` | 人读的错误描述 |
| `error.symbol` | 机器可读的符号（如 `UNKNOWN_POINT`），**前端分支请判这个，不要判中文** |
| `error.hint` | 人读的「下一步该怎么做」 |
| `error.detail` | 可选结构化细节。参数校验失败时是 `[{loc, msg, type}]`（最多 20 条）；`501` 时是 `{phase}` |

#### 特例：全局兜底 500

未捕获异常由 `server.py` 的全局处理器兜底，返回的是**裸 JSON，不是标准包络**：

```json
{"success": false, "error": "internal_error", "detail": "ValueError: xxx", "path": "/api/v1/..."}
```

前端需处理这种「非标准包络」响应（按 HTTP 状态码提示即可）。

### 1.3 错误码总表

码段约定：`0` 成功 / `4xxxx` 客户端问题 / `5xxxx` 服务端问题。**已发布的数字永不修改、永不复用。**

| code | symbol | HTTP | 含义 | hint（默认可直接展示给用户） |
|---|---|---|---|---|
| 0 | `OK` | 200 | 成功 | — |
| 40001 | `BAD_PARAM` | 400 | 参数错误 / 校验未通过 | 检查查询串或请求体的字段名与取值范围 |
| 40002 | `BAD_TIME_RANGE` | 400 | 时间窗口非法或超出覆盖范围 | start 不得晚于 end，且窗口不得超出数据覆盖范围 |
| 40003 | `UNKNOWN_POINT` | 400 | 点位 ID 不存在 | 点位 ID 取自 `GET /api/v1/spc/limits` 或 `GET /dict/point_dictionary` |
| 40004 | `UNKNOWN_ENUM` | 400 | 枚举值不存在 | 枚举值取自 `GET /dict/enum_dictionary` |
| 40005 | `CYPHER_FORBIDDEN` | 400 | Cypher 含写子句 | 只读白名单只允许 MATCH/RETURN/WITH/WHERE/ORDER/LIMIT |
| 40101 | `UNAUTHORIZED` | 401 | 未授权 | 请求头补 `Authorization: Bearer <JAC_API_TOKEN>` |
| 40301 | `PATH_FORBIDDEN` | 403 | 文件路径越界 | 只能访问白名单目录下的白名单后缀文件 |
| 40302 | `ROLE_DENIED` | 403 | 角色无权访问该字段/知识域 | 该字段对当前 `X-Role` 不可见 |
| 40401 | `NOT_FOUND` | 404 | 资源不存在 | 确认资源 ID 是否正确、数据是否已落库 |
| 40901 | `CONFLICT` | 409 | 状态冲突 / 幂等键已存在 | 幂等键已存在，或目标记录被锁定（如 `is_locked=1`） |
| 42201 | `UNPROCESSABLE` | 422 | 当前状态不允许该操作 | 如对已闭环工单重复验证 |
| 42901 | `RATE_LIMITED` | 429 | 并发超限 | 问答并发已满，稍后重试或改用流式接口 |
| 50001 | `INTERNAL` | 500 | 服务端内部错误 | 查看服务端日志（`JAC_LOG_LEVEL=INFO`） |
| 50101 | `NOT_IMPLEMENTED` | 501 | 能力已登记但未实现 | 见 `error.hint` 与 `error.detail.phase` |
| 50301 | `STORE_UNAVAILABLE` | 503 | 存储不可用 | 检查三库连通性（`GET /health?deep=1`） |
| 50302 | `AGENT_UNAVAILABLE` | 503 | Agent 不可用 | Agent 装配失败或 LLM 密钥缺失，见 `checks.llm_key` |

**Python 侧不要手写数字**，用 `core/api_errors.py` 的快捷构造函数：
`bad_param()` / `bad_time_range()` / `unknown_point()` / `unknown_enum()` / `cypher_forbidden()` /
`unauthorized()` / `path_forbidden()` / `role_denied()` / `not_found()` / `conflict()` /
`unprocessable()` / `rate_limited()` / `internal()` / `not_implemented()` /
`store_unavailable()` / `agent_unavailable()`。

### 1.4 分页约定

**请求参数**（所有分页接口一致）：

| 参数 | 类型 | 默认 | 约束 |
|---|---|---|---|
| `page` | int | `1` | ≥ 1，越界自动夹取 |
| `page_size` | int | `50` | 1 ~ **500**，超过 500 自动夹到 500 |

**响应 `meta` 扩展**：`page` / `page_size` / `total` / `pages`。

**响应 `data` 形状**：分页接口的 `data` 统一为 `{"items": [...], "total": N}` 形态（部分接口额外附带
汇总字段，如 `/supplier/scorecards` 会带 `summary`）。

> 前端 `http.js` 会自动把 `meta` 与 `data` 一起返回，业务层通常只需读 `items`。

### 1.5 时间与窗口约定

#### 三个时区（必须区分）

| 层 | 口径 | 示例 |
|---|---|---|
| **API 出参 / 前端展示** | `Asia/Shanghai` 本地时间 | `2026-11-03 14:05:00` |
| MySQL `DATETIME` | 本地时间（无时区） | `2026-11-03 14:05:00` |
| InfluxDB `_time` | **UTC** | `2026-11-03T06:05:00Z` |

差 8 小时。转换只在服务端做（`envelope.parse_time()` / `to_utc_rfc3339()`），客户端不要自己换算。

#### 时间参数写法

| 写法 | 含义 |
|---|---|
| `start=2026-11-01&end=2026-11-07` | 指定闭区间（**按日期**，自动补 `00:00:00` / `23:59:59`） |
| `start=2026-11-01T08:00:00&end=2026-11-01T18:00:00` | 指定到秒 |
| `days=30` | 相对窗口：从「数据最新日」往前推 30 天。**优先级低于 start/end** |

**约束**：

- `start` 不得晚于 `end`，否则 `40002 BAD_TIME_RANGE`。
- 窗口不得超出数据覆盖范围（POC 数据为 `2026-08-13 ~ 2026-11-12`），否则 `40002`。
- `days=0` 表示「使用接口默认窗口」，不是「今天」。

> ⚠️ InfluxDB 查询的 `range(start:)` **只接受 RFC3339 字符串**。传整数纳秒**不会报错，而是静默返回 0 行** ——
> 这是最容易被误判成「没数据」的坑。

### 1.6 缓存与 `refresh`

大部分 GET 接口带进程内 TTL 缓存，`?refresh=1` 强制重算。

| 域 | TTL | 说明 |
|---|---|---|
| `overview` | 60 s | KPI 跨 4 表 2 库，但页面频繁切 |
| `alarm` | 60 s | 报警由巡检写入，分钟级延迟可接受 |
| `trace` | 120 s | 追溯包体量大 |
| `supplier` / `equipment` / `knowledge` / `datahub` / `iqc` | 300 s | 快照类数据 |
| `rectify` | 30 s | 工单会被人工改动 |
| `spc` | **不缓存** | 曲线量大且会连续切点位 |

响应 `meta.cached=true` 表示命中缓存。**缓存 key 不含 `page` / `refresh`**，所以翻页不会重复计算。

### 1.7 NULL 与空值

- 所有接口**一律返回真正的 `null`**，禁止出现字面量 `"\N"`（前端会把字面量当字符串显示）。
- 缺失数值不要当 `0` 处理 —— `null` 与 `0` 在业务上完全不同（例如 `cpk: null` 表示样本不足，`cpk: 0` 表示能力为 0）。
- 统计类接口在样本不足时会返回 `insufficient: true` 并让相关指标为 `null`。

### 1.8 鉴权与角色

| 项 | 现状 |
|---|---|
| 主鉴权 | **POC 环境不校验**。生产由网关 / Nginx 层拦截 |
| 预留 token | `Authorization: Bearer <JAC_API_TOKEN>`（`.env` 配置后生效） |
| 受限操作角色 | 请求头 `X-Role: admin` 解锁受限操作（如控制限重算、控制限锁定） |
| 缺角色时 | `40302 ROLE_DENIED` |

**受限操作清单**：

| 接口 | 需要 `X-Role: admin` |
|---|---|
| `POST /api/v1/spc/limits/{point}/recalc` | ✅ |
| `PUT /api/v1/spc/limits/{point}/lock` | ✅ |
| `POST /api/v1/supplier/recompute` | ✅ |
| `POST /api/v1/supplier/spc/recompute` | ✅ |
| `POST /api/v1/datahub/import` | ✅ |

### 1.9 501 `NOT_IMPLEMENTED` 语义

**140 个 v1 路径（145 个端点）中，59 个返回 `501 NOT_IMPLEMENTED`**（Phase C/D 待交付）。它们**是真实存在的路由**，
不是拼错的 URL —— 只是实现未落地。

响应示例：

```json
{
  "code": 50101,
  "data": null,
  "message": "该能力已登记，Phase C 交付",
  "error": {
    "code": 50101,
    "symbol": "NOT_IMPLEMENTED",
    "message": "该能力已登记，Phase C 交付",
    "hint": "接口 /api/v1/spc/limits 已在路由表登记，数据契约见 API 文档；当前版本先返回 501",
    "detail": { "phase": "C" }
  }
}
```

**为什么是 501 而不是 404**：404 会被前端误读成「接口不存在 / 版本不匹配」，
而 501 带 `error.detail.phase`，前端可以据此显示「该功能建设中（Phase C）」而不是报错弹窗。

**集成方建议**：集成前先查[附录 A](#五附录-a59-个-501-not_implemented-端点)，
未实现的端点不要纳入对接范围。

### 1.10 幂等与写操作

| 场景 | 幂等性 |
|---|---|
| `POST /alarm/{id}/ack` | 重复确认不报错，更新 `acked_at` |
| `POST /alarm/{id}/dispatch` | 同一报警重复派单**不会**建第二张工单 |
| `POST /rectify` | **不幂等**：每次新建一个工单号（自动续接，客户端不要自造单号） |
| `POST /rectify/{rw_no}/verify` | 已闭环工单再次验证 → `42201 UNPROCESSABLE` |
| `POST /inspect/alarms/{id}/ack|mute|close` | 幂等，重复操作以最后一次为准 |
| `POST /kb/upload` | 按文件 SHA-256 幂等（同文件重复上传不重复入库） |
| `POST /graph/query` | 只读，天然幂等 |

**所有写操作都会落审计列**（`created_at` / `updated_at` / `operator`，`DATETIME(3)` 毫秒精度）。

---

## 二、系统接口（非 v1）

> 这些接口**不使用** v1 包络，格式各异，是给运维、排障、外部对齐用的。

### 2.1 `GET /health`

**永不返回 500**。任何子检查失败都降级为字段。

```bash
curl -s http://127.0.0.1:8012/health
```

```json
{
  "status": "ok",
  "service": "江淮尊界 S800 车门装配质量分析 Agent",
  "version": "1.0.0",
  "agent_ready": true,
  "port": 8012,
  "timezone": "Asia/Shanghai",
  "server_time": "2026-11-12 22:30:00",
  "checks": {
    "llm_key":   { "ok": true, "model": "deepseek-v4-flash", "masked": "sk-6b3…8bd5" },
    "dictionaries": {
      "ok": true, "n": 6,
      "items": [
        { "name": "point", "recorded": "a1b2…", "actual": "a1b2…", "match": true, "status": "ok" }
      ],
      "bad": []
    },
    "skills":   { "ok": true, "n": 16, "bad": [] },
    "subagents":{ "ok": true, "n": 7, "names": ["query_rewriter","query_router","report_builder",
                "general-purpose","spc_analyst","rca_investigator","asset_supply_analyst"], "bad": [] },
    "api_v1":   { "ok": true, "n_endpoints": 145, "n_required": 18, "n_modules": 20, "missing": [] }
  }
}
```

| 查询参数 | 说明 |
|---|---|
| `?deep=1` | 真实 ping MySQL / InfluxDB / Neo4j，结果并入 `checks.mysql/influx/neo4j`。耗时 0.3~1 s |

**`status` 取值**：`ok`（全绿）/ `degraded`（有子检查失败，但服务可用）。
**`agent_ready: false`** 表示 `/chat*` 与 `/qa/*` 会返回 503 `AGENT_UNAVAILABLE`，其余接口仍可用。

> **排障要点**：HTTP 200 ≠ 一切正常。必须看 `checks` 里 6 项字段。

### 2.2 `GET /meta`

元信息总表：存储规模、口径铁律、字典状态、点位清单、技能清单。

```bash
curl -s http://127.0.0.1:8012/meta
```

主要字段：

| 字段 | 内容 |
|---|---|
| `service` / `version` / `timezone` | 服务标识 |
| `stores.mysql` | `{database, n_tables, main_table, tables[]}` |
| `stores.influx` | `{url, org, bucket, n_measurements, measurements[], param_codes[]}` |
| `stores.neo4j` | `{uri, database, n_labels, n_nodes, n_relations, labels[]}` |
| `red_lines` | **11 条业务铁律**（数组，每条是完整句子） |
| `dictionaries` | 6 个字典的 `{name, path, recorded, actual, match, status}` |
| `points` | `{n: 56, doors: ["右前门","右后门","左前门","左后门"], ids: [...]}` |
| `skills` | 16 个技能的 `{name, description}` |
| `runtime_symbols` | 运行期注册表的键列表（排障用） |

**11 条口径铁律**（`red_lines`，外部系统做口径对齐时必须遵守）：

1. `tightening_result` 在 MySQL 与 InfluxDB 各有一份，**绝不求和**。
2. 规格限只来自 `conf/jac_spec_limits.json`，**禁止用 ±3σ 反推**。
3. **永不输出 OEE 整数值**，只给三因子就绪度。
4. `P-TMP` 必须带 `equipment` 过滤。
5. InfluxDB 时间窗只接受 RFC3339。
6. 良率分母是 **79 个生产日**，不是 92 个日历日。
7. `mes_curve_feature` 只保留约 20% 的 OK 曲线，不能用来算 NOK 率。
8. 缺陷码只有 6 个：`D-ANG` / `D-HIGH` / `D-LOW` / `D-PT` / `D-SEAL` / `D-WD`。
9. 相关系数 `|r| < 0.5` 时**不给方向结论**。
10. 快照表按业务键取**最新** `snapshot_date`。
11. **追溯召回数量 ≠ 异常规模**。

### 2.3 `GET /dict/{name}`

返回 `dict/<name>.json` 或 `conf/<name>.json` 的原始内容。

| 参数 | 说明 |
|---|---|
| `name` | 仅允许 `[A-Za-z0-9_-]`（防目录穿越）。越界 → `40301 PATH_FORBIDDEN` |

可用名称：

| name | 内容 |
|---|---|
| `point_dictionary` | 56 个点位定义（含规格限、关键度、所属车门） |
| `equipment_dictionary` | 26 类设备资源 |
| `ts_dictionary` | 时序 measurement / tag / field 谱系 |
| `graph_dictionary` | 图谱 9 类节点 + 9 类关系 |
| `enum_dictionary` | 全部枚举（状态 / 等级 / 缺陷码 / 来源） |
| `jac_spec_limits` | 规格上下限（唯一真相源） |
| `inspect_plans` / `supplier_alert_rules` / `supplier_score_weights` | 技能层业务配置 |

### 2.4 `GET /skills`

16 个技能清单。

```json
[
  {
    "name": "jac-spc",
    "description": "SPC 控制图与过程能力：Cpk/Cmk、判异 R1–R8、控制限管理",
    "dir": "/root/projects/jac_mock_project/skills/jac-spc",
    "entry": "/root/projects/jac_mock_project/skills/jac-spc/scripts/main.py",
    "allowed_tools": ["mes_sql", "ts_query", "run_skill"],
    "frontmatter_error": null
  }
]
```

`frontmatter_error` 非 `null` 表示该技能 `SKILL.md` 不合规（`/health` 的 `checks.skills` 也会变红）。

### 2.5 `GET /download`

下载 `DOWNLOAD_ROOTS` 白名单目录下的白名单后缀文件。

| 参数 | 类型 | 说明 |
|---|---|---|
| `path` | string（必填） | 相对路径或绝对路径 |

**白名单**：

- 目录：`log/reports/`（`REPORT_DIR`）/ `log/output/`（`OUTPUT_DIR`）/ `data/uploads/`（`UPLOAD_DIR`）/ `data/`（`DATA_DIR`）
- 后缀：`.md` / `.html` / `.htm` / `.csv` / `.json` / `.txt` / `.pdf` / `.xlsx` / `.png` / `.svg`

越界 → `40301 PATH_FORBIDDEN`；不存在 → `40401 NOT_FOUND`。

### 2.6 `GET /docs` / `GET /redoc` / `GET /openapi.json`

标准 FastAPI 文档。`/openapi.json` 当前含 **148 条路径 / 153 个操作**（v1 的 140 个路径 / 145 个端点，其余为系统接口与 chat）。

> `openapi.json` 的顶层 `tags` 为空数组（各模块 tags 定义在路由上，未汇总到顶层的 `tags[]` 中）。
> 用 `python tools/openapi_assert.py` 可与基线快照比对，端点增删会被显式列出。

---

## 三、对话与问答接口

系统提供**两套并存的问答入口**，都走同一个 Agent 运行时：

| 入口 | 用途 | 建议 |
|---|---|---|
| `POST /chat` `/chat/stream` `/chat/health` | 原始对话通道 | 调试、内部工具 |
| `POST /api/v1/qa/ask` `/qa/stream` `/qa/health` | 业务问答通道（带包络、带推荐问句、带反馈） | **前端页面与外部集成用这个** |

### 3.1 `POST /chat`

请求体 `ChatRequest`：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `query` | string | ✅ | 用户问题 |
| `conversation_id` | string | | 会话 ID（= checkpointer 的 `thread_id`） |
| `thread_id` | string | | `conversation_id` 的别名，二者传一个即可 |
| `history` | array | | 无状态模式的历史消息 `[{"role":"user"|"assistant","content":"..."}]`。**传了 history 就不依赖服务端上下文** |

响应 `ChatResponse`：

| 字段 | 类型 | 说明 |
|---|---|---|
| `success` | bool | |
| `answer` | string | 最终答复（Markdown） |
| `thread_id` | string | 本次会话 ID，**下一轮必须带回** |
| `intent` | string | 关键词意图判定：`spc` / `anomaly` / `trace` / `supplier` / `yield` / `maintenance` / `oee` / `general` |
| `elapsed_ms` | int | 总耗时 |
| `tool_calls` | array | `[{name, label, elapsed_ms, output_preview}]` |
| `subagent_outputs` | object | `{subagent_name: output}` |
| `debug_events` | array | 完整事件流（调试用，体量大） |
| `error` | string \| null | 失败原因 |

**已知行为**：会话内容目前**只落日志、不落库**（`jac_conversation` / `jac_message` 表已建，
DAO 待 Phase D）。所以多轮对话依赖进程内 `InMemorySaver`，或由前端传 `history`。

### 3.2 `POST /chat/stream`（SSE）

请求体同 `ChatRequest`。响应 `Content-Type: text/event-stream`，每帧 `data: {json}\n\n`。

#### 13 种事件类型

| `type` | 时机 | 字段 |
|---|---|---|
| `status` | 阶段切换 | `phase`（`thinking` / `tooling` / `generating` / `done`）、`message` |
| `log` | 过程留痕 | `message` |
| `token` | 正文增量 | `content` |
| `reasoning` | 推理增量（默认关闭 thinking，通常不出现） | `content` |
| `segment_break` | 正文分段（旁白结束、开始调工具） | `segment_index` |
| `tool_start` | 工具开始 | `tool_name`、`label` |
| `tool_end` | 工具结束 | `tool_name`、`output`（截断 600 字）、`elapsed_ms` |
| `subagent_start` | 子 Agent 派发 | `subagent_name`、`label` |
| `subagent_end` | 子 Agent 返回 | `subagent_name`、`output`（截断 2000 字） |
| `full_text` | 结束前 | `text`（完整正文，前端用它整段替换增量拼接结果） |
| `done` | 结束 | `thread_id`、`elapsed_ms`、`tool_calls`、`subagent_outputs` |
| `error` | 失败 | `kind`、`error`、`hint` |
| `attachment_parse` | 附件解析完成（仅带 `attachments` 时出现，每个附件一帧） | `attachment_id`、`name`、`kind`、`format`、`status`、`rows`、`chars`、`index`、`message` |

#### 帧样例

```
data: {"type":"status","phase":"thinking","message":"正在理解问题..."}

data: {"type":"tool_start","tool_name":"point_capability","label":"正在计算拧紧能力指数（Cpk/Cpl/Cpu）..."}

data: {"type":"tool_end","tool_name":"point_capability","output":"{\"point\":\"LH-09\",\"cpk\":1.21...}","elapsed_ms":842}

data: {"type":"segment_break","segment_index":1}

data: {"type":"token","content":"LH-09 的 Cpk 为"}

data: {"type":"full_text","text":"LH-09 的 Cpk 为 1.21（n=1284，90 天窗口），达到 B 级..."}

data: {"type":"done","thread_id":"th_9f3c...","elapsed_ms":13842,"tool_calls":[...],"subagent_outputs":{}}
```

#### 前端处理要点

1. **不要把 `reasoning` 混进正文**。它是思考过程，混进去会让答案变成一堆自言自语。
2. **用 `segment_break` 折叠旁白**。模型调工具前常写一句计划，那不是答案。
3. **以 `full_text` 为准整段替换**，增量拼接只用于实时显示（拼接可能因网络重传产生重复）。
4. **判完成请看 `done` 事件**，不要用「文本够长 / 不含『正在』」这种启发式 ——
   实测这种启发式会在流式刚开始就误判完成，且测试会「假绿」。

#### 工具与子 Agent 的中文文案

`tool_start.label` 与 `subagent_start.label` 由 `prompts/tools.py` 的 `TOOL_LABELS` /
`SUBAGENT_LABELS` 提供，**前端不要自己维护一份映射**。

| 工具名 | label |
|---|---|
| `mes_sql` | 正在查询 MES 事实库（MySQL）... |
| `list_points` | 正在读取 56 个拧紧点位目录... |
| `describe_point` | 正在读取点位定义与规格限... |
| `point_capability` | 正在计算拧紧能力指数（Cpk/Cpl/Cpu）... |
| `ts_query` | 正在查询时序库（InfluxDB）... |
| `ts_profile` | 正在做时序统计画像（均值/极值/趋势）... |
| `graph_trace` | 正在做全链路追溯（Neo4j 图谱）... |
| `graph_overview` | 正在读取图谱规模与标签分布... |
| `run_skill` | 正在调用技能脚本... |
| `finalize_report` | 正在落盘分析报告... |

| 子 Agent | label |
|---|---|
| `query_rewriter` | 正在改写问题（多轮消解 / 口径澄清）... |
| `query_router` | 正在判定业务域与取数路径... |
| `report_builder` | 正在组织报告结构与结论... |
| `general-purpose` | 正在跨库取数（MySQL / InfluxDB / Neo4j）... |
| `spc_analyst` | 正在做 SPC 与过程能力分析... |
| `rca_investigator` | 正在排查异常根因与闭环... |
| `asset_supply_analyst` | 正在分析设备/供应商/追溯... |

> 另有 9 个**内置工具**（`write_todos` / `ls` / `read_file` / `write_file` / `edit_file` /
> `glob` / `grep` / `execute` / `task`），它们没有中文 label，前端直接显示工具名即可。

#### 限额

| 项 | 值 |
|---|---|
| `RECURSION_LIMIT` | 60（单轮最多 60 个 LangGraph 步，含子 Agent 内部步数） |
| `tool_end.output` 截断 | 600 字符 |
| `subagent_end.output` 截断 | 2000 字符 |
| 单次会话耗时 | 典型 10~40 s；3 个子 Agent 的复杂问题 60~90 s |

### 3.3 `GET /chat/health`

```json
{
  "ok": true,
  "agent_ready": true,
  "llm": {"model": "deepseek-v4-flash", "base_url": "...", "api_key_configured": true},
  "n_tools": 20,
  "n_subagents": 7,
  "recursion_limit": 60
}
```

### 3.4 `POST /api/v1/qa/ask`（业务问答，同步）

请求体：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `question` | string | ✅ | 用户问题 |
| `conversation_id` | string | | 会话 ID；缺省新建 |
| `thread_id` | string | | LangGraph thread_id；与 `conversation_id` 二选一 |
| `history` | array | | 历史轮次 `[{role, content}]` |
| `attachments` | array<string> | | 附件 ID 列表（`att-…`，来自 `POST /api/v1/attachments`）；后端把解析结果作为上下文注入本轮提问 |
| `include_trace` | int | | `1` = 返回 `tool_calls` / `subagent_outputs` / `debug_events` |

响应（`data` 内）：

```json
{
  "answer": "LH-09 的 Cpk 为 1.21 ...",
  "thread_id": "th_9f3c...",
  "conversation_id": "th_9f3c...",
  "intent": "spc",
  "elapsed_ms": 13842,
  "tool_calls": [],
  "subagent_outputs": {},
  "debug_events": [],
  "error": null
}
```

**错误**：Agent 未就绪 → `503 50302 AGENT_UNAVAILABLE`。

### 3.5 `POST /api/v1/qa/stream`（业务问答，SSE）

请求体：`question`（✅）/ `conversation_id` / `thread_id` / `history` / `attachments`。
事件协议**与 `/chat/stream` 完全一致**（13 种 `type`），另在上游多推 `attachment_parse`（见下）。

带附件时的事件顺序固定为：`status(thinking)` → `attachment_parse` × N → 正常的工具/推理/正文流。
前端据此可以先展示「读到了什么」，再等模型输出。

```
data: {"type":"attachment_parse","attachment_id":"att-3f2a…","name":"返修记录.xlsx","kind":"document",
       "format":"xlsx","status":"ready","rows":30,"chars":418,"index":0,"message":"已解析 返修记录.xlsx（xlsx · 30 行）"}
```

```bash
curl -N -X POST http://127.0.0.1:8012/api/v1/qa/stream \
  -H 'Content-Type: application/json' \
  -d '{"question":"LH-09 这个点位的 Cpk 是多少？"}'
```

> ⚠️ 反向代理后必须 `proxy_buffering off`，否则前端收不到增量（表现：转圈几十秒后一次性全出现）。

### 3.6 `POST /api/v1/qa/feedback`

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `thread_id` | string | ✅ | 被评价的会话 ID |
| `message_id` | string | | 具体消息 ID |
| `helpful` | int | | `1` = 有用（默认），`0` = 无用 |
| `reason` | string | | 无用原因（驱动提示词迭代） |
| `operator` | string | | 评价人 |

### 3.7 `GET /api/v1/qa/suggestions`

推荐问句（按当前数据状态动态生成）。

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `domain` | string | | 限定业务域 |
| `limit` | int | `6` | 返回条数 |

```json
{
  "items": [{ "id": "s1", "domain": "spc", "text": "LH-09 最近 90 天 Cpk 是否达标？", "reason": "该点位 Cpk 处于 B 级边缘" }],
  "total": 6,
  "domain": null,
  "domains": ["spc","trace","supplier","equipment","rectify"],
  "generatedAt": "2026-11-12 22:30:00"
}
```

### 3.8 `GET /api/v1/qa/health`

问答链路自检：LLM key 状态、Agent 就绪、工具数、子 Agent 计数。比 `/chat/health` 多带包络与阶段信息。

### 3.9 `/api/v1/attachments`（问答附件：图片多模态 / 文档解析）

附件是问答的「输入侧扩展」：上传后得到 `attachmentId`，提问时把它放进 `/qa/ask`、`/qa/stream`
的 `attachments` 数组即可。

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/api/v1/attachments` | 上传（`multipart/form-data`，字段 `files` 可重复 + `thread_id`） |
| `GET` | `/api/v1/attachments` | 列出某会话附件（`thread_id` ✅ / `limit`=50） |
| `GET` | `/api/v1/attachments/{attachment_id}` | 详情（含 `status` / `format` / `rows` / `chars` / `previewUrl`） |
| `DELETE` | `/api/v1/attachments/{attachment_id}` | 删除记录并清理磁盘文件 |
| `GET` | `/api/v1/attachments/{attachment_id}/content` | 原始文件字节（`<img :src>` 内联预览 / `?download=1` 下载） |

**分两路处理**（判断依据是后缀 + magic number，不看客户端给的 `Content-Type`）：

| 类型 | 后缀 | 处理 |
|---|---|---|
| 图片 | `.png/.jpg/.jpeg/.webp/.bmp` | 调视觉模型 `core/mm_runtime.describe_image` 产出文字描述（单张上限 5MB） |
| 文本 | `.txt/.md/.csv/.json/.log` | 按编码解码（UTF-8 / GBK 兜底） |
| Word | `.docx` | `python-docx`，抽段落 + 表格（表格转 Markdown） |
| Excel | `.xlsx` | `openpyxl`，前 3 个 sheet / 每 sheet 前 20 行转 Markdown 表 |
| PDF | `.pdf` | `pypdf`，逐页抽文本（扫描件无文字层 → `status=failed` 并说明原因） |

> 为什么要「先转成文字」：中间件 `_DeepSeekTextOnlyMiddleware` 会把所有非文本内容块替换成
> `[非文本内容已过滤: mime]`。所以图片必须**在调用模型之前**转成描述文字，
> 文档在入库时就把解析结果存成 Markdown 片段，提问时按 `inline_chars` 预算内联进 HumanMessage。

**部分成功语义**：一次传 3 个文件，其中 1 个格式不支持，返回仍是 `200 + 包络`：

```json
{
  "code": 0,
  "data": {
    "items": [ { "attachmentId": "att-3f2a…", "name": "返修记录.xlsx", "kind": "document",
                 "format": "xlsx", "rows": 30, "chars": 418, "status": "ready",
                 "summaryLine": "返修记录.xlsx（xlsx · 1 sheet · 30 行）",
                 "previewUrl": "/api/v1/attachments/att-3f2a…/content" } ],
    "rejected": [ { "name": "setup.exe", "reason": "不支持的文件类型：.exe" } ],
    "threadId": "web-m3k2-8f1a",
    "accepted": 1,
    "failed": 1,
    "limits": { "maxFiles": 3, "maxMb": 20, "maxImageMb": 5, "allowedExts": [".pdf", ".docx", "…"] }
  },
  "message": "ok"
}
```

**限额**（`conf/attachment_limits.json`，可通过 `data.limits` 读到）：单批 3 个、文档 20MB、图片 5MB、
内联预算 `inline_chars=6000` / `inline_total_chars=12000`、解析超时 30s、视觉超时 60s、保留 7 天。

**错误**：

| 场景 | 包络 |
|---|---|
| 没传任何 `files` | `400 40001 BAD_PARAM` |
| `GET /attachments` 缺 `thread_id` | `400 40001 BAD_PARAM` |
| 附件不存在 / 已过期 | `404 40401 NOT_FOUND` |
| 归档库不可用 | `503 50301 STORE_UNAVAILABLE` |

**注意**：`/attachments/{id}/content` 返回的是**文件字节**，不是 JSON 包络（`<img>` 需要它）。
失败时用 HTTP 状态码 + JSON 错误体表达。

---

## 四、业务域接口（`/api/v1`）

> 每节先给端点表（✅ = 已实现，⚠️ 501 = 已登记未实现），再给已实现接口的关键响应结构。
> 所有接口的公共参数 `refresh`（0/1）、分页参数 `page` / `page_size` 不再逐个重复说明。

### 4.1 overview 总览

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/overview/kpi` | 总览 KPI ✅ |

#### `GET /api/v1/overview/kpi`

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `days` | int | `0` | 相对窗口天数 |
| `start` / `end` | string | | 绝对窗口 |
| `line` | string | | 产线筛选 |
| `door` | string | | 车门筛选（`LH`/`LR`/`RH`/`RR`） |
| `refresh` | int | `0` | 绕过 60 s 缓存 |

`data` 结构：

```json
{
  "vehicles": 4108,
  "tightenRecords": 230048,
  "okCount": 228867,
  "nokCount": 1181,
  "okRate": 0.99487,
  "defectCount": 1181,
  "defectTop": [{ "code": "D-PT", "name": "扭矩超差", "n": 412, "ratio": 0.349 }],
  "spc": { "total": 128, "levels": { "预警": 31, "红灯": 12, "判异": 4 } },
  "rwClosed": 42,
  "rwOpen": 17,
  "minHealth": 61.2,
  "worstEquipment": [{ "code": "SPD-07", "name": "拧紧轴 07", "score": 61.2 }],
  "healthDate": "2026-11-12",
  "cpkAvg": 1.18,
  "cpkLow": [{ "point": "LH-09", "cpk": 0.93 }],
  "cpkLowCount": 7,
  "cpkGrade": [{ "grade": "A", "n": 12 }, { "grade": "B", "n": 24 }],
  "worstCpk": {
    "point": "LH-09", "n": 1284, "mean": 41.2, "sd": 1.85, "sdWithin": 1.62,
    "min": 34.1, "max": 47.8, "nok": 31, "lsl": 36.0, "usl": 46.0,
    "cp": 1.03, "cpk": 0.93, "cpl": 1.07, "cpu": 0.93, "grade": "C"
  }
}
```

> `worstCpk` 里的 `sd` 是总体标准差，`sdWithin` 是**组内标准差**（Cpk 用的是后者）。
> 用总体 σ 会把班次间偏移算进普通波动，导致 Cpk 虚高。

### 4.2 spc 统计过程控制

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/spc/package` | SPC 数据包（limits + cpk + series + events 全量） ✅ |
| `GET` | `/api/v1/spc/series` | 单点位时序 ✅ |
| `GET` | `/api/v1/spc/cpk` | 单点位 Cpk ✅ |
| `GET` | `/api/v1/spc/limits` | 全部点位控制限 ⚠️ 501 |
| `GET` | `/api/v1/spc/limits/{point}` | 单点位控制限明细 ⚠️ 501 |
| `POST` | `/api/v1/spc/limits/{point}/recalc` | 重算控制限 ⚠️ 501 |
| `PUT` | `/api/v1/spc/limits/{point}/lock` | 锁定/解锁控制限 ⚠️ 501 |
| `GET` | `/api/v1/spc/events` | 判异事件列表 ⚠️ 501 |
| `GET` | `/api/v1/spc/events/{spc_id}` | 判异事件详情 ⚠️ 501 |
| `POST` | `/api/v1/spc/events/{spc_id}/verify` | 判异确认/误报标记 ⚠️ 501 |
| `GET` | `/api/v1/spc/capability/list` | 能力表 ⚠️ 501 |
| `GET` | `/api/v1/spc/capability/dashboard` | 能力看板 ⚠️ 501 |

> **前端注意**：SPC 页面目前只调用 `package` / `series` / `cpk` 三个已实现端点。
> 控制限、判异事件相关的 9 个端点属于 Phase C，调用会得到 501。

#### `GET /api/v1/spc/package`

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `days` | int | `0` | 窗口天数 |
| `start` / `end` | string | | 绝对窗口 |
| `point` | string | | 单点位；缺省返回全部 |
| `include_series` | int | `1` | `0` = 不返曲线序列（**大幅减小响应体，列表页建议传 0**） |
| `refresh` | int | `0` | 注意：spc 域**不缓存**，此参数无实际作用 |

#### `GET /api/v1/spc/series`

| 参数 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `point` | string | ✅ | | 点位 ID，如 `LH-09` |
| `start` / `end` | string | | | 窗口 |
| `shift` | string | | | 班次筛选（`白班`/`夜班`） |
| `status` | string | | | 只取某状态（`OK`/`NOK`） |
| `limit` | int | | `5000` | 最大点数 |

`data`：按时间升序的三元组数组

```json
{
  "point": "LH-09",
  "n": 1284,
  "series": [["2026-11-01 08:05:00", 41.2, "OK"], ["2026-11-01 08:09:00", 39.8, "NOK"]],
  "lsl": 36.0, "usl": 46.0, "ucl": 46.4, "cl": 41.1, "lcl": 35.8
}
```

#### `GET /api/v1/spc/cpk`

| 参数 | 类型 | 必填 | 默认 |
|---|---|---|---|
| `point` | string | ✅ | |
| `start` / `end` | string | | |
| `days` | int | | `0` |
| `shift` | string | | |
| `refresh` | int | | `0` |

`data` 结构同 `overview/kpi` 的 `worstCpk`，另加 `insufficient`（样本不足时为 `true`）。

### 4.3 alarm 报警

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/alarm/list` | 报警列表（内嵌 rootCause / trace / action 三段） ✅ |
| `GET` | `/api/v1/alarm/stats` | 报警统计 ✅ |
| `GET` | `/api/v1/alarm/{alarm_id}` | 报警详情 ✅ |
| `POST` | `/api/v1/alarm/{alarm_id}/ack` | 确认/静默 ✅ |
| `POST` | `/api/v1/alarm/{alarm_id}/dispatch` | 派单（生成整改工单） ✅ |

#### `GET /api/v1/alarm/list`

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `level` | string | | 等级（红灯/预警/提示） |
| `status` | string | | 状态（待处理/已确认/已派单/已闭环/已静默） |
| `point` | string | | 点位 |
| `source` | string | | 来源（SPC/缺陷/巡检/设备） |
| `start` / `end` / `days` | | `30` | 窗口 |
| `keyword` | string | | 全文关键词 |
| `pool` | string | `mes` | 报警池：`mes`（MES 事实推导）/ `inspect`（巡检实例） |
| `page` / `page_size` | int | `1` / `50` | |

`data.items[]` 单条结构：

```json
{
  "id": "ALM-S0031",
  "eventId": "EVT-20261103-0031",
  "kind": "spc",
  "level": "红灯",
  "source": "SPC",
  "title": "LH-09 连续 7 点上升（R3）",
  "time": "2026-11-03 14:05:00",
  "point": "LH-09",
  "part": "左前门锁扣螺母",
  "station": "ST-030",
  "tool": "SPD-07",
  "value": 46.8,
  "lcl": 35.8, "cl": 41.1, "ucl": 46.4,
  "vin": "HFC2026A0001234",
  "disposition": "待处理",
  "status": "待处理",
  "rootCause": "参数层：拧紧轴 07 扭矩标定漂移（首次预警 11-03）",
  "trace": "同批次 LOT-20261102-03（86 台）· 同供应商 SUP-T1-002",
  "action": "建议重标定 SPD-07 并复核该点位最近 200 台车",
  "pool": "mes"
}
```

#### `GET /api/v1/alarm/stats`

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `start` / `end` / `days` | | `30` | 窗口 |
| `group_by` | string | `level` | 聚合维度：`level` / `point` / `source` / `day` |
| `pool` | string | `mes` | 报警池 |

```json
{
  "total": 128,
  "levels":  [{ "k": "红灯", "n": 12 }, { "k": "预警", "n": 31 }],
  "statuses":[{ "k": "待处理", "n": 26 }],
  "story":   [{ "k": "S1", "n": 18 }],
  "event":   [{ "k": "spc", "n": 44 }],
  "inspect": [{ "k": "equipment_health", "n": 9 }],
  "pools":   [{ "k": "mes", "n": 96 }, { "k": "inspect", "n": 32 }],
  "topPoints":[{ "point": "LH-09", "n": 14 }],
  "levelsOrder": ["红灯","预警","提示"],
  "groupBy": "level",
  "groups": [{ "k": "红灯", "n": 12 }],
  "window": { "start": "2026-10-14", "end": "2026-11-12", "days": 30 },
  "generatedAt": "2026-11-12 22:30:00"
}
```

#### `GET /api/v1/alarm/{alarm_id}`

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `include_answer` | int | `0` | `1` = 附带 Agent 生成的处置建议 |

#### `POST /api/v1/alarm/{alarm_id}/ack`

| 参数 | 位置 | 类型 | 默认 | 说明 |
|---|---|---|---|---|
| `operator` | query | string | | 确认人 |
| `note` | query | string | | 备注 |
| `mute_hours` | query | int | `0` | `>0` = 同时静默相应小时数 |

> **实现细节**：历史报警（`ALM-S*` / `ALM-B*`）在写入前会先 `adopt_alarm` 收养成实例 ——
> 否则对只读推导行做确认等于写空气（返回成功但查不到）。

#### `POST /api/v1/alarm/{alarm_id}/dispatch`

| 参数 | 位置 | 类型 | 说明 |
|---|---|---|---|
| `resp_dept` | query | string | 责任部门 |
| `resp_person` | query | string | 责任人 |
| `measure` | query | string | 措施 |
| `plan_finish` | query | string | 计划完成日期 `YYYY-MM-DD` |
| `operator` | query | string | 派单人 |

返回生成的整改工单号。**同一报警重复派单不会建第二张工单。**

### 4.4 trace 追溯

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/trace/package` | 追溯数据包 ✅ |
| `GET` | `/api/v1/trace/{vin}` | 按 VIN 正向追溯 ✅ |
| `GET` | `/api/v1/trace/lot/{lot}` | 按批次反向追溯 ✅ |
| `GET` | `/api/v1/trace/links` | 追溯关系明细 ⚠️ 501 |
| `GET` | `/api/v1/trace/bom` | 多级 BOM 展开 ⚠️ 501 |
| `GET` | `/api/v1/trace/impact` | 影响面评估 ⚠️ 501 |
| `POST` | `/api/v1/trace/evidence` | 追溯存证 ⚠️ 501 |

#### `GET /api/v1/trace/package`

| 参数 | 类型 | 默认 |
|---|---|---|
| `lot` | string | |
| `line` | string | |
| `limit` | int | `200` |
| `include_vehicle` | int | `1` |
| `refresh` | int | `0` |

```json
{
  "lots": [{ "lot": "LOT-20261102-03", "vehicleCount": 86, "supplier": "SUP-T1-002", "material": "M-LOCK-0021" }],
  "batchChain": [{ "level": "T1", "lot": "...", "parent": "..." }],
  "vehicles": [{ "vin": "HFC2026A0001234", "buildTime": "2026-11-02 10:21", "status": "已装配" }],
  "links": [{ "from": "...", "to": "...", "type": "CONSUMES" }],
  "stats": { "nVehicles": 86, "nLots": 3, "nSuppliers": 2 },
  "filters": { "lot": null, "line": null }
}
```

> `/trace/{vin}` 返回的单个车辆对象**形状与 `package.vehicles[i]` 一致**，前端可复用同一个渲染组件。

### 4.5 supplier 供应商

全部 23 个端点**已实现**。

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/supplier/profile` | 质量画像全量快照 |
| `GET` | `/api/v1/supplier/list` | 供应商主数据清单 |
| `GET` | `/api/v1/supplier/scorecards` | 六维评分卡清单 |
| `GET` | `/api/v1/supplier/dimensions` | 评分维度与权重定义 |
| `POST` | `/api/v1/supplier/recompute` | 重算评分卡（admin） |
| `GET` | `/api/v1/supplier/risk/distribution` | 风险分布 |
| `GET` | `/api/v1/supplier/alerts` | 预警列表 |
| `POST` | `/api/v1/supplier/alerts/{alert_id}/dispatch` | 预警推送/派单 |
| `GET` | `/api/v1/supplier/alert-rules` | 预警规则字典 |
| `GET` | `/api/v1/supplier/exposure` | 来料暴露量分析 |
| `GET` | `/api/v1/supplier/spc/violations` | SPC 判异清单 |
| `POST` | `/api/v1/supplier/spc/recompute` | 重算供应商 SPC（admin） |
| `GET` | `/api/v1/supplier/t1/profiles` | T1 六维画像清单（红/黄/绿） |
| `GET` | `/api/v1/supplier/t1/summary` | T1 画像汇总（色带/评级/六维均分） |
| `POST` | `/api/v1/supplier/t1/recompute` | 重算 T1 画像（幂等，admin） |
| `GET` | `/api/v1/supplier/t1/{code}` | T1 画像卡（六维 + 变更/索赔明细） |
| `GET` | `/api/v1/supplier/t1/{code}/trend` | T1 画像趋势 |
| `GET` | `/api/v1/supplier/{code}` | 单供应商详情 |
| `GET` | `/api/v1/supplier/{code}/trend` | 指标趋势 |
| `GET` | `/api/v1/supplier/{code}/scorecard` | 评分卡 |
| `GET` | `/api/v1/supplier/{code}/penetration` | 子供应商穿透 |
| `GET` | `/api/v1/supplier/{code}/spc` | SPC 控制图与判异 |
| `GET` | `/api/v1/supplier/{code}/spc/series` | 单册控制图绘图数据 |

> ⚠️ **路由顺序**：`/supplier/{code}` 是动态段，因此所有静态子路径（`profile` / `list` /
> `scorecards` / `alerts` …）必须在注册时**排在 `{code}` 之前**，否则 `profile` 会被当成供应商编码。
> 新增静态子路径时务必注意。`/t1/profiles`、`/t1/summary` 同样要排在 `/t1/{code}` 之前。

#### T1 六维质量画像（`/api/v1/supplier/t1/*`）

T1（一级供应商）单独一套口径，**只在 T1 级建模**：来料合格率 28 / 过程能力 28 /
交付履约 14 / 整改及时率 10 / 变更频次 10 / 索赔 10（权重写在 `conf/supplier_t1_weights.json`）。
窗口是**滚动 28 天**（`window.snapshot_days`），与评分卡 8 周窗口不是一回事。

**红/黄/绿**由评级派生：A/B→绿、C→黄、D/E→红；**一票否决（`veto=true`）直接判红**，
且评级封顶 D —— 否决不是扣分，是压档。

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/supplier/t1/profiles` | 清单，红→黄→绿排序 |
| `GET` | `/api/v1/supplier/t1/summary` | 色带/评级分布 + 六维均分 + 最差三家 |
| `POST` | `/api/v1/supplier/t1/recompute` | 按快照重算并落库（幂等） |
| `GET` | `/api/v1/supplier/t1/{code}` | 画像卡 + 六维明细 + 变更/索赔明细 + 穿透 |
| `GET` | `/api/v1/supplier/t1/{code}/trend` | 历次快照分数轨迹 |

`GET /api/v1/supplier/t1/profiles` 参数：

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `snapshot_date` | string | 最新 | 快照日，缺省取 `mes_supplier` 能解析到的最新快照 |
| `band` | string | | `红` / `黄` / `绿`（**服务端过滤**，非 `红/黄/绿` 报 40001） |
| `risk` | string | | `高` / `中` / `低` |
| `keyword` | string | | 供应商编码/名称模糊匹配 |
| `veto_only` | int | `0` | `1` = 只看触发否决的（必然是红灯） |
| `page` / `page_size` | int | `1`/`50` | `page_size` 上限 500 |

`items[]` 单条（`meta.snapshotDate` 与 `meta.stats` 一并返回，避免前端二次请求）：

```json
{
  "code": "SUP-T1-003",
  "name": "芜湖锁具科技（模拟）",
  "level": "T1",
  "snapshotDate": "2026-11-09",
  "score": 68.34,
  "grade": "D",
  "gradeLabel": "预警",
  "band": "红",
  "bandCode": "red",
  "risk": "高",
  "riskScore": 38.38,
  "veto": true,
  "vetoReason": "重大不符合项纠正措施逾期未闭环（2026-10-30）",
  "dims": [
    { "code": "incoming", "name": "来料合格率", "weight": 28,
      "score": 51.93, "contribution": 14.54,
      "indicators": [{ "key": "iqc_pass_rate", "name": "批次合格率", "weight": 40,
                       "value": 58.33, "score": 0 }] }
  ],
  "metrics": { "iqc_pass_rate": 58.3333, "cpk_min": null, "chg_cnt": 1, "claim_amount": 2.2 },
  "process": { "cpkMin": null, "cpkOkPct": null, "spcRed": 0, "spcJudge": 0 },
  "computedAt": "2026-11-19 15:06:01",
  "engineVersion": "1.0"
}
```

`GET /api/v1/supplier/t1/{code}` 在上面基础上再补三块：

```json
{
  "changeEvents": [
    { "eventNo": "iqc:T1-003-1026", "source": "iqc", "refNo": "T1-003-1026",
      "materialNo": "BOM-LF-003", "materialName": "左前车门门锁总成",
      "occurredOn": "2026-10-26", "qty": 17,
      "reason": "判定不合格但让步接收（已批准的规格偏离）" }
  ],
  "claimEvents": [
    { "eventNo": "rt:T1-003-1105:BOM-LF-003:严重", "batchNo": "T1-003-1105",
      "materialNo": "BOM-LF-003", "defectLevel": "严重", "defectQty": 5,
      "unitAmount": 200, "amount": 1000, "occurredOn": "2026-11-05" }
  ],
  "penetration": {
    "own": 68.34, "child": 73.47, "penetration": 69.62,
    "children": [{ "code": "SUP-T2-001", "name": "宁波紧固件（模拟）", "score": 51.93 }]
  }
}
```

> **变更/索赔是派生指标，不是录入的**：变更频次来自 IQC `让步接收` 处置 + 整改单里
> 来源为变更（`变更/工程变更/ECN/ECR`）的问题；索赔来自 IQC `退货` 批次的缺陷明细，
> 按缺陷等级折算单价（致命/严重/轻微 → `derivation.claim.unit_amount_by_level`）。
> 同一批次的多个检验项只算**一次变更事件**（物料取数量最大的一条）。
>
> ⚠️ **已知数据缺口**：POC 的 `mes_supplier_process_sample` 只覆盖 T2/T3，T1 没有过程
> 样本，因此**过程能力维（权重 28）一律记中性 80 分，`process.cpkMin` 为 `null`**。
> 页面上必须显示「无过程数据」而**不是** 0 分或"良好"——不要把这个空值当 bug 修掉。

`POST /api/v1/supplier/t1/recompute?snapshot_date=2026-11-09` 返回：

```json
{ "snapshot": "2026-11-09", "suppliers": 6, "written": 6 }
```

同一快照重算是幂等的（先删后写），`written` 恒等于 `suppliers`。

#### `GET /api/v1/supplier/profile`

| 参数 | 类型 | 说明 |
|---|---|---|
| `start` / `end` | string | 窗口 |
| `level` | string | 层级（T1/T2/T3） |
| `risk` | string | 风险等级 |
| `refresh` | int | 绕过 300 s 缓存 |

```json
{
  "dates": ["2026-11-05","2026-11-12"],
  "snapshots": { "2026-11-12": [ /* scorecard 列表 */ ] },
  "latest": [ /* 最新快照 */ ],
  "alerts": [{ "alertId":"SA-0007", "supplierCode":"SUP-T1-002", "level":"红灯", "dim":"quality", "message":"...", "time":"..." }],
  "levels": [{ "k":"T1","n":6 }],
  "distribution": [{ "k":"高","n":3 }],
  "stats": { "nSuppliers": 14, "avgScore": 82.4, "vetoCount": 1 },
  "generatedAt": "2026-11-12 22:30:00"
}
```

#### `GET /api/v1/supplier/scorecards`

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `snapshot_date` | string | 最新 | 快照日期 |
| `risk` / `grade` / `level` | string | | 筛选 |
| `keyword` | string | | 编码/名称关键词 |
| `veto_only` | int | `0` | 只看触发否决条款的 |
| `page` / `page_size` | int | `1`/`50` | |

`items[]` 单条：

```json
{
  "code": "SUP-T1-002",
  "name": "芜湖某某锁具有限公司",
  "level": "T1",
  "accessLevel": "A",
  "snapshotDate": "2026-11-12",
  "score": 71.3,
  "ownScore": 68.9,
  "childScore": 78.5,
  "penetrationScore": 71.3,
  "grade": "C",
  "gradeLabel": "关注",
  "risk": "高",
  "riskScore": 78.2,
  "veto": false,
  "vetoReason": null,
  "openRed": 2,
  "engineVersion": "score-1.0.0",
  "metrics": { "iqcPassRate": 0.962, "spcViolations": 4, "rectifyOverdue": 1, "rpn": 168 }
}
```

> `penetrationScore = ownScore × 0.75 + childScore × 0.25`。
> `veto=true` 时**总分直接压到 D 级**，不由加权结果决定。
> `engineVersion` 用于追溯「这条结论是用哪版口径算的」。

#### `GET /api/v1/supplier/dimensions`

```json
{
  "dimensions": [
    { "key": "quality", "name": "质量表现", "weight": 0.25, "indicators": ["iqcPassRate","nokRate"] },
    { "key": "spc",     "name": "过程稳定", "weight": 0.25 },
    { "key": "delivery","name": "交付影响", "weight": 0.15 },
    { "key": "rectify", "name": "整改效率", "weight": 0.15 },
    { "key": "risk",    "name": "风险事件", "weight": 0.10 },
    { "key": "trace",   "name": "追溯能力", "weight": 0.10 }
  ],
  "source": "conf/supplier_score_weights.json"
}
```

#### `GET /api/v1/supplier/{code}/spc/series`

| 参数 | 必填 | 说明 |
|---|---|---|
| `code` | ✅ | 供应商编码 |
| `material_no` | ✅ | 物料号 |
| `metric_code` | ✅ | 指标码（如 `iqc_pass_rate` / `nok_rate`） |
| `snapshot_date` | | 快照日 |

返回**基线点 + 判异期点 + 冻结控制限**三段。控制限只用 8 周基线期计算，判异期数据不回灌控制限。

#### `POST /api/v1/supplier/spc/recompute`

| 参数 | 类型 | 说明 |
|---|---|---|
| `snapshot_date` | string | 快照日 |
| `supplier_code` | string | 单供应商；缺省全部 |

需要 `X-Role: admin`。

### 4.6 equipment 设备

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/equipment/health` | 健康度（latest + 趋势） ✅ |
| `GET` | `/api/v1/equipment/health/snapshot` | 历史快照序列 ⚠️ 501 |
| `GET` | `/api/v1/equipment/list` | 设备台账 ⚠️ 501 |
| `GET` | `/api/v1/equipment/downtime/summary` | 非计划停机汇总 ⚠️ 501 |
| `GET` | `/api/v1/equipment/maintenance/window` | 最优维护窗口 ⚠️ 501 |
| `GET` | `/api/v1/equipment/fmea` | 设备失效模式 ⚠️ 501 |
| `GET` | `/api/v1/equipment/{code}/health` | 单设备健康度 ⚠️ 501 |
| `GET` | `/api/v1/equipment/{code}/ts-anomaly` | 单设备时序异常 ⚠️ 501 |
| `GET` | `/api/v1/equipment/{code}/leadtime` | 预警提前量 ⚠️ 501 |
| `GET` | `/api/v1/equipment/{code}/drift` | 参数漂移 ⚠️ 501 |

> 设备域目前**只有 `/equipment/health` 已实现**，其余 9 个是 Phase C。

#### `GET /api/v1/equipment/health`

| 参数 | 类型 | 说明 |
|---|---|---|
| `snapshot_date` | string | 缺省取最新 |
| `line` | string | 产线 |
| `equipment_type` | string | 设备类型 |
| `min_score` | number | 只看低于该分数的 |
| `refresh` | int | 绕过 300 s 缓存 |

```json
{
  "snapshotDate": "2026-11-12",
  "dates": ["2026-11-05", "2026-11-12"],
  "latest": [
    { "code": "SPD-07", "name": "拧紧轴 07", "type": "tightening_spindle", "line": "L1",
      "score": 61.2, "grade": "C", "degradeMetric": "torque_sd", "threshold": 2.4,
      "failWindow": "2026-11-20 ~ 2026-11-25", "maintainWindow": "2026-11-15 ~ 2026-11-18" }
  ],
  "healthTrend": [{ "date": "2026-11-05", "avg": 84.1 }],
  "tempTrend":   [{ "date": "2026-11-05", "v": 23.4 }],
  "focus": ["SPD-07"],
  "thresholds": { "score": { "A": 85, "B": 75, "C": 65 }, "torque_sd": 2.4 },
  "stats": { "n": 26, "avgScore": 84.6, "belowC": 1 }
}
```

> 快照表按业务键取**最新** `snapshot_date`（`red_lines` 第 10 条）。

### 4.7 knowledge / graph / fmea 知识图谱

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/knowledge/package` | 知识库全量包 ✅ |
| `GET` | `/api/v1/knowledge/ontology` | 本体定义 ⚠️ 501 |
| `GET` | `/api/v1/knowledge/cases` | 失效分析案例集 ⚠️ 501 |
| `GET` | `/api/v1/graph/overview` | 图谱概览 ⚠️ 501 |
| `POST` | `/api/v1/graph/query` | Cypher 只读查询 ⚠️ 501 |
| `GET` | `/api/v1/graph/trace` | 图谱追溯 ⚠️ 501 |
| `GET` | `/api/v1/graph/path` | 最短路径 ⚠️ 501 |
| `GET` | `/api/v1/graph/node/{label}/{node_id}` | 单节点详情 ⚠️ 501 |
| `GET` | `/api/v1/fmea/list` | FMEA 清单 ✅ |
| `GET` | `/api/v1/fmea/{fm_id}` | 单条详情 ⚠️ 501 |
| `POST` | `/api/v1/fmea/{fm_id}/writeback` | 案例回流 PFMEA ⚠️ 501 |

#### `GET /api/v1/knowledge/package`

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `category` | string | | 分类筛选 |
| `include_fmea` | int | `1` | 是否并入 FMEA |
| `limit_nodes` | int | `500` | 图谱节点上限 |
| `refresh` | int | `0` | 绕过 300 s 缓存 |

```json
{
  "stats": { "nNodes": 4478, "nLinks": 4508, "nCategories": 9, "nFmea": 42 },
  "categories": [{ "k": "Point", "n": 56 }],
  "nodes": [{ "id": "LH-09", "label": "Point", "name": "左前门锁扣螺母", "props": {} }],
  "links": [{ "source": "LH-09", "target": "FM-0007", "type": "FAILURE_MODE" }],
  "fmea": [ /* 同 /fmea/list 的 items */ ],
  "dims": [{ "k": "参数层", "n": 12 }],
  "counts": { "byLabel": {}, "byRelation": {} },
  "filters": { "category": null },
  "generatedAt": "2026-11-12 22:30:00"
}
```

#### `GET /api/v1/fmea/list`

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `dim` | string | | 四维分类（参数层/硬件层/运维层/来料层） |
| `process` / `equipment` | string | | 工序 / 设备 |
| `min_rpn` | number | | RPN 下限 |
| `order_by` | string | `rpn` | `rpn` / `s` / `o` / `d` |
| `page` / `page_size` | int | `1`/`50` | |

`items[]`：

```json
{
  "id": "FM-0007",
  "process": "门锁装配",
  "equipment": "SPD-07",
  "mode": "锁扣螺母扭矩超差",
  "cause": "拧紧轴标定漂移",
  "dim": "硬件层",
  "effect": "车门异响 / 密封失效",
  "s": 8, "o": 4, "d": 5, "rpn": 160, "rpnCheck": 160,
  "detect": "扭矩在线监控 + SPC R3",
  "control": "每 5000 次标定 / 每周点检",
  "history": [{ "date": "2026-10-21", "n": 3 }]
}
```

> `rpn = s × o × d`；`rpnCheck` 是服务端重算的校验值，两者不一致说明数据被改坏了。

#### `POST /api/v1/graph/query`（⚠️ 501，契约已定）

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `cypher` | string | ✅ | | 只读 Cypher |
| `limit` | int | | `200` | 结果行上限（最大 2000） |
| `params` | object | | | Cypher 参数 |

**只读白名单**：`MATCH` / `RETURN` / `WITH` / `WHERE` / `ORDER` / `LIMIT` / `SKIP` / `UNWIND` / `OPTIONAL`。
出现 `CREATE` / `MERGE` / `SET` / `DELETE` / `REMOVE` / `CALL` / `LOAD` / `DROP` → `40005 CYPHER_FORBIDDEN`。

### 4.8 rectify 整改闭环

全部 8 个端点**已实现**。

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/rectify/list` | 工单列表 |
| `GET` | `/api/v1/rectify/stats` | 闭环统计（含 AC-11 判定） |
| `POST` | `/api/v1/rectify` | 新建工单 |
| `GET` | `/api/v1/rectify/{rw_no}` | 工单详情（含时间线） |
| `PATCH` | `/api/v1/rectify/{rw_no}` | 更新工单 |
| `POST` | `/api/v1/rectify/{rw_no}/feedback` | 整改反馈 |
| `POST` | `/api/v1/rectify/{rw_no}/verify` | 效果验证 |
| `POST` | `/api/v1/rectify/{rw_no}/close` | 关闭工单 |

#### `GET /api/v1/rectify/list`

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `status` | string | | `待处理` / `进行中` / `已闭环` |
| `source` | string | | 来源 |
| `dept` / `person` | string | | 责任部门 / 责任人 |
| `kb` | string | | 是否已回流知识库 |
| `start` / `end` | string | | 窗口 |
| `keyword` | string | | 关键词 |
| `page` / `page_size` | int | `1`/`50` | |

`items[]`：

```json
{
  "rw": "RW-2026-0042",
  "source": "SPC判异",
  "problem": "LH-09 连续 7 点上升",
  "dept": "工艺部",
  "person": "张工",
  "create": "2026-11-03",
  "measure": "重标定 SPD-07",
  "plan": "2026-11-10",
  "actual": "2026-11-08",
  "status": "已闭环",
  "verify": "通过",
  "kb": "是",
  "closed": true,
  "overdue": false
}
```

#### `GET /api/v1/rectify/stats`

| 参数 | 类型 | 默认 |
|---|---|---|
| `start` / `end` | string | |
| `days` | int | `90` |
| `source` / `dept` | string | |

返回闭环率、超期数、按来源/部门分布，以及 **AC-11 验收达标判定**（`passed` 由计算得出，不是写死的）。

#### `POST /api/v1/rectify`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `problem_desc` | string | ✅ | | 问题描述 |
| `source` | string | | `缺陷` | `SPC判异` / `缺陷` / `预测维护` |
| `resp_dept` / `resp_person` | string | | | 责任部门 / 责任人 |
| `measure` | string | | | 初始措施 |
| `plan_finish` | string | | | 计划完成日 `YYYY-MM-DD` |
| `link_type` | string | | | `alarm` / `spc` / `trace` / `equipment` |
| `link_ref` | string | | | 关联对象 ID |
| `thread_id` | string | | | 来源对话 |
| `operator` | string | | | 建单人 |

**工单号由服务端自动续接**（`RW-YYYY-NNNN`），客户端不要自造。

#### `PATCH /api/v1/rectify/{rw_no}`

字段：`resp_dept` / `resp_person` / `measure` / `plan_finish` / `status` / `operator` / `note`。
每次变更写一条 `jac_rectify_event`（时间线）。

#### `POST /api/v1/rectify/{rw_no}/feedback`

| 字段 | 必填 | 说明 |
|---|---|---|
| `measure` | ✅ | 实际整改措施 |
| `actual_finish` | | 实际完成日 |
| `operator` / `note` | | |

状态 → `进行中`。

#### `POST /api/v1/rectify/{rw_no}/verify`

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `result` | string | `通过` | `通过` / `不通过` |
| `metric` | string | | 验证指标，如 `LH-09.cpk` |
| `before` / `after` | number | | 前后值 |
| `verify_result` | string | | 结论文字 |
| `operator` | string | | |

**已闭环工单再次验证 → `42201 UNPROCESSABLE`。**

#### `POST /api/v1/rectify/{rw_no}/close`

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `actual_finish` | string | | 实际完成日 |
| `verify_result` | string | | 验证结论 |
| `feedback_kb` | string | `是` | 是否回流知识库（`是`/`否`） |
| `operator` | string | | |

### 4.9 inspect 巡检

全部 15 个端点**已实现**。

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/inspect/overview` | 巡检总览 |
| `GET` | `/api/v1/inspect/stats` | 告警实例计数 |
| `GET` | `/api/v1/inspect/scheduler` | 调度器运行状态 |
| `GET` | `/api/v1/inspect/plans` | 计划列表 |
| `PATCH` | `/api/v1/inspect/plans/{task_id}` | 修改计划 |
| `POST` | `/api/v1/inspect/plans/{task_id}/run` | 立即执行 |
| `POST` | `/api/v1/inspect/run-all` | 一键全跑 |
| `GET` | `/api/v1/inspect/runs` | 执行台账 |
| `GET` | `/api/v1/inspect/runs/latest` | 每个计划最近一次 |
| `GET` | `/api/v1/inspect/alarms` | 告警实例列表 |
| `GET` | `/api/v1/inspect/alarms/{alarm_id}` | 告警详情 |
| `POST` | `/api/v1/inspect/alarms/{alarm_id}/ack` | 确认 |
| `POST` | `/api/v1/inspect/alarms/{alarm_id}/mute` | 静默 N 分钟 |
| `POST` | `/api/v1/inspect/alarms/{alarm_id}/close` | 人工闭环 |
| `POST` | `/api/v1/inspect/alarms/{alarm_id}/dispatch` | 派单 |

#### `GET /api/v1/inspect/overview`

```json
{
  "taskTotal": 3, "taskEnabled": 3,
  "lastRun": { "taskId": "spc_daily", "at": "2026-11-12 02:00:03", "status": "ok", "hits": 12, "ms": 8420 },
  "nextRun": { "taskId": "spc_daily", "at": "2026-11-13 02:00:00" },
  "runs24h": 6, "failed24h": 0, "hits24h": 31, "newHits24h": 9,
  "alarms": { "total": 41, "pending": 26, "acked": 10, "closed": 5, "muted": 0,
              "levels": { "红灯": 8, "预警": 18, "提示": 15 } },
  "pending": 26,
  "trend": [{ "date": "2026-11-06", "n": 4 }],
  "serverTime": "2026-11-12 22:30:00",
  "timezone": "Asia/Shanghai"
}
```

#### `GET /api/v1/inspect/plans`

| 参数 | 类型 | 默认 |
|---|---|---|
| `enabled_only` | int | `0` |

`items[]`：

```json
{
  "taskId": "spc_daily",
  "kind": "spc_violation",
  "kindName": "SPC 判异巡检",
  "name": "每日 SPC 判异",
  "cron": "0 2 * * *",
  "enabled": true,
  "params": { "days": 1, "level": ["红灯","判异"] },
  "lastRunAt": "2026-11-12 02:00:03",
  "lastStatus": "ok",
  "lastMs": 8420,
  "lastHits": 12,
  "lastWatermark": 1284,
  "updatedAt": "2026-11-10 09:12:00",
  "nextRunAt": "2026-11-13 02:00:00"
}
```

> **watermark** 是「上次扫到哪」，只对新数据判异，避免每轮重复告警。

#### `PATCH /api/v1/inspect/plans/{task_id}`

| 参数 | 位置 | 类型 | 说明 |
|---|---|---|---|
| `cron` | query | string | 5 段式 cron |
| `enabled` | query | int | 0/1 |
| `params` | query | string | JSON 字符串 |

**改完无需重启**：调度器每 60 s 对账一次 `(cron, enabled)` 指纹。

#### `POST /api/v1/inspect/plans/{task_id}/run`

立即执行一次，不等 cron。返回本次执行产物（`hits` / `ms` / `run_id`）。

#### `POST /api/v1/inspect/run-all`

| 参数 | 位置 | 类型 | 说明 |
|---|---|---|---|
| `kinds` | query | string | 逗号分隔的类型；缺省全部启用中的计划 |

#### `GET /api/v1/inspect/runs`

| 参数 | 类型 | 默认 |
|---|---|---|
| `task_id` / `kind` / `status` | string | |
| `page` / `page_size` | int | `1`/`20` |

#### `GET /api/v1/inspect/alarms`

| 参数 | 类型 | 默认 |
|---|---|---|
| `kind` / `level` / `status` / `subject` / `keyword` | string | |
| `page` / `page_size` | int | `1`/`20` |

#### 告警实例状态操作

| 接口 | 参数（全部 query） |
|---|---|
| `POST .../ack` | `operator`=`巡检员`、`note` |
| `POST .../mute` | `operator`=`巡检员`、`minutes`=`60`、`note` |
| `POST .../close` | `operator`=`巡检员`、`note` |
| `POST .../dispatch` | `operator`=`巡检员`、`dept`=`质量部`、`person`、`measure`、`plan_finish` |

#### `GET /api/v1/inspect/scheduler`

专门用来排查「巡检没有自动跑」：

```json
{
  "running": true,
  "engine": "BackgroundScheduler",
  "timezone": "Asia/Shanghai",
  "jobs": [{ "taskId": "spc_daily", "cron": "0 2 * * *", "nextRunAt": "2026-11-13 02:00:00" }],
  "lastReconcileAt": "2026-11-12 22:29:00",
  "enabledByEnv": true
}
```

若 `running=false`：检查 `JAC_INSPECT_ENABLED`（=0 则关闭）、`JAC_ENV`（=`test` 则关闭）、
以及是否运行在 pytest 进程下（检测到 pytest 会禁用调度器）。

### 4.10 iqc 来料检验

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/iqc/list` | 检验记录列表 ✅ |
| `GET` | `/api/v1/iqc/stats` | 检验统计 ✅ |
| `GET` | `/api/v1/iqc/{inspect_no}` | 单条详情 ✅ |

#### `GET /api/v1/iqc/list`

| 参数 | 类型 | 默认 |
|---|---|---|
| `supplier_code` / `supplier_name` / `material_no` / `batch_no` | string | |
| `judge_result` | string | 判定结果 |
| `inspect_item` | string | 检验项 |
| `start` / `end` / `days` | | `0` |
| `page` / `page_size` | int | `1`/`50` |

`items[]`：

```json
{
  "no": "IQC-2026-008421",
  "material": "M-LOCK-0021",
  "batch": "LOT-20261102-03",
  "supplier": "SUP-T1-002",
  "item": "锁扣螺母扭矩",
  "std": "36.0 ~ 46.0",
  "lo": 36.0, "hi": 46.0,
  "val": 45.6,
  "result": "合格",
  "date": "2026-11-02",
  "rangeCheck": "in"
}
```

> `rangeCheck` 是服务端做的规格复核（`in` / `high` / `low`），用于发现「判定为合格但实际超差」的数据质量问题。

### 4.11 datahub 数据中台

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/datahub/ingest` | 数据接入概览 ✅ |
| `GET` | `/api/v1/datahub/govern` | 数据治理总览 ✅ |
| `GET` | `/api/v1/datahub/consistency` | 跨库一致性 ✅ |
| `GET` | `/api/v1/datahub/bom-integrity` | BOM 层级完整性 ✅ |
| `GET` | `/api/v1/datahub/ts-continuity` | 时序连续性 ✅ |
| `GET` | `/api/v1/datahub/service` | 能力服务清单 ✅ |
| `GET` | `/api/v1/datahub/catalog` | 数据资产目录 ✅ |
| `POST` | `/api/v1/datahub/import` | 批量导入登记 ⚠️ 501 |

#### `GET /api/v1/datahub/ingest`

```json
{
  "rows": [
    { "source": "MySQL", "role": "MES 事实库", "status": "ok", "target": "jac_poc_mes",
      "n": 19, "unit": "表", "detail": "主表 mes_tightening_result 230,048 行" },
    { "source": "InfluxDB", "role": "时序库", "status": "ok", "target": "poc_ts",
      "n": 3, "unit": "measurement", "detail": "约 149.8 万点" },
    { "source": "Neo4j", "role": "图谱库", "status": "ok", "target": "neo4j",
      "n": 9, "unit": "标签", "detail": "4,478 节点 / 4,508 关系" },
    { "source": "文件", "role": "字典与规格限", "status": "ok", "target": "dict/ conf/",
      "n": 6, "unit": "字典", "detail": "SHA-256 全部匹配" }
  ],
  "stores": [ /* 同上，结构化版本 */ ],
  "generatedAt": "2026-11-12 22:30:00"
}
```

#### `GET /api/v1/datahub/consistency`

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `entity` | string | | 限定实体 |
| `tolerance_pct` | number | `99.5` | 一致率下限（低于则判不通过） |

#### `GET /api/v1/datahub/service`

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `domain` | string | | 限定业务域 |
| `implemented_only` | int | `0` | `1` = 只列已实现的端点 |

> 这个接口是**给集成方做能力盘点的**：返回已登记端点的用途与鉴权要求，可直接核对是否 501。

#### `GET /api/v1/datahub/catalog`

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `kind` | string | `mysql` | `mysql` / `influx` / `neo4j` |
| `name` | string | | 具体表 / measurement / 标签 |

#### `POST /api/v1/datahub/import`（⚠️ 501，契约已定）

| 字段 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `source` | string | ✅ | | `UPLOAD_DIR` 下的相对路径（csv/excel） |
| `target` | string | ✅ | | 目标逻辑表名 |
| `dry_run` | int | | `1` | `1` = 只校验不落地（**默认 dry_run，安全**） |
| `mapping` | object | | | 列名映射 `{源列: 目标列}` |

需要 `X-Role: admin`。**只写 landing 区，不碰 MES 库。**

### 4.12 qa 问答

见 [第三章](#三对话与问答接口)。5 个端点全部已实现：

| 方法 | 路径 |
|---|---|
| `POST` | `/api/v1/qa/ask` |
| `POST` | `/api/v1/qa/stream` |
| `GET` | `/api/v1/qa/suggestions` |
| `POST` | `/api/v1/qa/feedback` |
| `GET` | `/api/v1/qa/health` |

### 4.13 conversations 会话

**全部 5 个端点返回 ⚠️ 501**（Phase D 待交付，`jac_conversation` / `jac_message` 表已建好，DAO 未实现）。

| 方法 | 路径 | 参数（契约已定） |
|---|---|---|
| `GET` | `/api/v1/conversations` | `keyword` / `start` / `end` / `page`=1 / `page_size`=20 |
| `GET` | `/api/v1/conversations/{thread_id}` | `include_messages`=1 / `limit`=200 |
| `DELETE` | `/api/v1/conversations/{thread_id}` | `hard`=0（0=软删）/ `operator` |
| `GET` | `/api/v1/conversations/{thread_id}/export` | `fmt`=`md`（`md`/`json`）/ `download`=1 |
| `POST` | `/api/v1/conversations/batch-delete` | body: `thread_ids`（✅ array<string>）/ `operator` |

### 4.14 reports 报告

**全部 3 个端点返回 ⚠️ 501**。

| 方法 | 路径 | 参数 |
|---|---|---|
| `GET` | `/api/v1/reports` | `keyword` / `thread_id` / `start` / `end` / `page`=1 / `page_size`=20 |
| `GET` | `/api/v1/reports/{report_id}` | `fmt`=`markdown` |
| `GET` | `/api/v1/reports/{report_id}/download` | `fmt`=`md` / `inline`=0 |

> 当前要下载报告请用 `GET /download?path=log/reports/xxx.md`（白名单目录 + 后缀检查已实现）。

### 4.15 usage 用量

**全部 4 个端点返回 ⚠️ 501**。

| 方法 | 路径 | 参数 |
|---|---|---|
| `GET` | `/api/v1/usage/summary` | `start` / `end` / `days`=7 / `group_by`=`day` |
| `GET` | `/api/v1/usage/requests` | `path` / `status` / `min_ms` / `start` / `end` / `days`=1 / 分页 |
| `GET` | `/api/v1/usage/efficiency` | `days`=7 / `domain` |
| `GET` | `/api/v1/usage/pricing` | `refresh`=0 |

### 4.16 release 验收

**全部 4 个端点返回 ⚠️ 501**。

| 方法 | 路径 | 参数 |
|---|---|---|
| `GET` | `/api/v1/release/acceptance` | `only_failed`=0（AC-01~12） |
| `GET` | `/api/v1/release/gt` | `dim` / `include_answer`=0（GT-01~05） |
| `GET` | `/api/v1/release/cases` | `priority` / `domain`（TC-01~15） |
| `GET` | `/api/v1/release/regression` | `include_output`=0 / `timeout`=180 |

### 4.17 oee 就绪度

**全部 4 个端点返回 ⚠️ 501**。

| 方法 | 路径 | 参数 |
|---|---|---|
| `GET` | `/api/v1/oee/readiness` | `start` / `end` / `days`=30 / `line` / `refresh`=0 |
| `GET` | `/api/v1/oee/plan-vs-actual` | `start` / `end` / `days`=30 / `group_by`=`day` |
| `GET` | `/api/v1/oee/availability` | `equipment` / `line` / `start` / `end` / `days`=30 |
| `GET` | `/api/v1/oee/gaps` | `target`=`full` |

> ⚠️ **口径提醒**：本系统**永不输出 OEE 整数值**（`red_lines` 第 3 条），只给三因子就绪度。
> 集成方不要期望 `oee: 0.73` 这样的字段。

### 4.18 kb 知识库

**全部 7 个端点返回 ⚠️ 501**（Phase D）。

| 方法 | 路径 | 参数 / 字段 |
|---|---|---|
| `POST` | `/api/v1/kb/upload` | multipart: `file`✅ / `title` / `category`=`未分类` / `version`=`v1` / `operator` |
| `GET` | `/api/v1/kb/documents` | `category` / `doc_type` / `parse_status` / `title` / `start` / `end` / 分页 |
| `GET` | `/api/v1/kb/search` | `q`✅ / `mode`=`keyword` / `category` / `doc_id` / `top_k`=10 / `highlight`=1 |
| `POST` | `/api/v1/kb/documents/{doc_id}/parse` | `force`=0 / `ocr`=0 |
| `POST` | `/api/v1/kb/documents/{doc_id}/chunk` | `chunk_size`=800 / `overlap`=80 / `replace`=1 |
| `GET` | `/api/v1/kb/documents/{doc_id}/preview` | `q` / `section` / `fmt`=`html` |
| `GET` | `/api/v1/kb/documents/{doc_id}/download` | `inline`=0 |

`category` 取值：`工艺规范` / `失效案例` / `整改案例` / `标准作业` / `供应商资料` / `未分类`。

### 4.19 ts 时序

全部 3 个端点**已实现**。

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/api/v1/ts/sources` | 时序数据源清单 |
| `GET` | `/api/v1/ts/points` | 点位清单 |
| `GET` | `/api/v1/ts/samples` | 曲线读数 |

#### `GET /api/v1/ts/sources`

```json
{
  "available": true,
  "bucket": "poc_ts",
  "sources": [
    { "measurement": "mes_tool_metric", "n_points": 1268000, "n_params": 8,
      "start": "2026-08-13T00:00:00Z", "end": "2026-11-12T23:55:00Z", "interval": "5m" },
    { "measurement": "mes_env_metric", ... },
    { "measurement": "tightening_result", ... }
  ],
  "totals": { "n_points": 1498000, "n_measurements": 3 },
  "notes": ["tightening_result 与 MySQL 的 mes_tightening_result 是同一事实的两个投影，不可求和"]
}
```

> **这是唯一会降级的端点**：时序库连不上时仍返 `200`，`available=false` 并给 `reason`。
> 前端据此显示「时序库未连接」而不是白屏。设计上刻意不让一个库不可用拖垮整个页面。

#### `GET /api/v1/ts/points`

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `source` | string | `tightening` | `tightening` / `tool` / `env` |
| `group` | string | | 分组 |
| `keyword` | string | | 关键词 |
| `live` | int | `1` | 是否附实时统计 |
| `refresh` | int | `0` | |

#### `GET /api/v1/ts/samples`

| 参数 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `entity` | string | ✅ | | 实体（设备码 / 点位 ID） |
| `source` | string | | `tightening` | |
| `param` | string | | | 参数码。**`P-TMP` 必须同时带 `entity`**（该参数有双重语义） |
| `start` / `end` / `days` | | | `0` | 窗口（服务端转 RFC3339） |
| `profile` | string | | `raw` | `raw` / `agg`（服务端降采样） |
| `max_points` | int | | `2000` | 降采样后最大点数 |
| `with_status` | int | | `1` | 是否附规格上下限与越限标记 |

返回原始/降采样点、全窗口统计与规格限。

### 4.20 ping 自检

#### `GET /api/v1/ping`

```json
{
  "code": 0,
  "data": {
    "pong": true,
    "prefix": "/api/v1",
    "n_endpoints": 145,
    "n_modules": 20,
    "n_required": 18,
    "missing": []
  },
  "message": "",
  "meta": { "...": "..." }
}
```

**这是部署与重构后的第一道闸门**：`missing` 非空说明前端依赖的某个端点被删了。

`REQUIRED_ENDPOINTS`（18 个，必须与前端 `src/api/index.js` 对齐）：

```
/overview/kpi   /spc/package    /spc/series     /spc/cpk        /alarm/list
/alarm/{alarm_id}               /trace/package  /trace/{vin}    /trace/lot/{lot}
/supplier/profile               /supplier/t1/profiles           /equipment/health
/knowledge/package
/rectify/list   /iqc/list       /qa/ask
/conversations  /conversations/{thread_id}
```

---

## 五、附录 A：59 个 `501 NOT_IMPLEMENTED` 端点

按模块分组。**集成前请核对本清单，未实现的端点不要纳入对接范围。**

### spc（9 个）

```
GET   /api/v1/spc/limits
GET   /api/v1/spc/limits/{point}
POST  /api/v1/spc/limits/{point}/recalc
PUT   /api/v1/spc/limits/{point}/lock
GET   /api/v1/spc/events
GET   /api/v1/spc/events/{spc_id}
POST  /api/v1/spc/events/{spc_id}/verify
GET   /api/v1/spc/capability/list
GET   /api/v1/spc/capability/dashboard
```

### knowledge / graph / fmea（9 个）

```
GET   /api/v1/knowledge/ontology
GET   /api/v1/knowledge/cases
GET   /api/v1/graph/overview
POST  /api/v1/graph/query
GET   /api/v1/graph/trace
GET   /api/v1/graph/path
GET   /api/v1/graph/node/{label}/{node_id}
GET   /api/v1/fmea/{fm_id}
POST  /api/v1/fmea/{fm_id}/writeback
```

### equipment（9 个）

```
GET   /api/v1/equipment/health/snapshot
GET   /api/v1/equipment/list
GET   /api/v1/equipment/downtime/summary
GET   /api/v1/equipment/maintenance/window
GET   /api/v1/equipment/fmea
GET   /api/v1/equipment/{code}/health
GET   /api/v1/equipment/{code}/ts-anomaly
GET   /api/v1/equipment/{code}/leadtime
GET   /api/v1/equipment/{code}/drift
```

### kb（7 个）

```
POST  /api/v1/kb/upload
GET   /api/v1/kb/documents
GET   /api/v1/kb/search
POST  /api/v1/kb/documents/{doc_id}/parse
POST  /api/v1/kb/documents/{doc_id}/chunk
GET   /api/v1/kb/documents/{doc_id}/preview
GET   /api/v1/kb/documents/{doc_id}/download
```

### conversations（5 个）

```
GET    /api/v1/conversations
GET    /api/v1/conversations/{thread_id}
DELETE /api/v1/conversations/{thread_id}
GET    /api/v1/conversations/{thread_id}/export
POST   /api/v1/conversations/batch-delete
```

### trace（4 个）

```
GET   /api/v1/trace/links
GET   /api/v1/trace/bom
GET   /api/v1/trace/impact
POST  /api/v1/trace/evidence
```

### usage（4 个）

```
GET   /api/v1/usage/summary
GET   /api/v1/usage/requests
GET   /api/v1/usage/efficiency
GET   /api/v1/usage/pricing
```

### release（4 个）

```
GET   /api/v1/release/acceptance
GET   /api/v1/release/gt
GET   /api/v1/release/cases
GET   /api/v1/release/regression
```

### oee（4 个）

```
GET   /api/v1/oee/readiness
GET   /api/v1/oee/plan-vs-actual
GET   /api/v1/oee/availability
GET   /api/v1/oee/gaps
```

### reports（3 个）

```
GET   /api/v1/reports
GET   /api/v1/reports/{report_id}
GET   /api/v1/reports/{report_id}/download
```

### datahub（1 个）

```
POST  /api/v1/datahub/import
```

**合计**：9 + 9 + 9 + 7 + 5 + 4 + 4 + 4 + 4 + 3 + 1 = **59**

**已实现**：140 − 59 = **81** 个（含 `/api/v1/ping`）。

> 核对命令：`grep -rn 'nyi(' routes/api_v1/*.py | wc -l` → 应为 `61`（59 个端点 + 2 处函数定义/文档）。

---

## 六、附录 B：140 个 v1 端点总表

> ✅ = 已实现，⚠️ 501 = 已登记未实现。
> 按模块分组，组内按路径字母序。

### attachments（5 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `POST` | `/api/v1/attachments` | 上传附件（多文件、部分成功；图片走多模态、文档走解析器） | ✅ |
| `GET` | `/api/v1/attachments` | 某会话的附件列表（`thread_id` 必填） | ✅ |
| `GET` | `/api/v1/attachments/{attachment_id}` | 附件详情（解析摘要 / `previewUrl`） | ✅ |
| `DELETE` | `/api/v1/attachments/{attachment_id}` | 删除附件记录并清理磁盘文件 | ✅ |
| `GET` | `/api/v1/attachments/{attachment_id}/content` | 原始文件字节（内联预览 / `?download=1`） | ✅ |

### alarm（5 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/api/v1/alarm/list` | 报警列表（内嵌 rootCause / trace / action 三段） | ✅ |
| `GET` | `/api/v1/alarm/stats` | 报警统计（按等级/点位/来源/日趋势聚合） | ✅ |
| `GET` | `/api/v1/alarm/{alarm_id}` | 报警详情（单条，结构同列表元素） | ✅ |
| `POST` | `/api/v1/alarm/{alarm_id}/ack` | 确认/静默报警（写 jac_alarm_event） | ✅ |
| `POST` | `/api/v1/alarm/{alarm_id}/dispatch` | 报警派单（联动生成整改工单，写 jac_rectify_ticket） | ✅ |

### conversations（5 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/api/v1/conversations` | 会话列表（按最近活跃倒序，含轮次数与首问摘要） | ⚠️ 501 |
| `POST` | `/api/v1/conversations/batch-delete` | 批量删除会话（连同 jac_message 级联清理） | ⚠️ 501 |
| `DELETE` | `/api/v1/conversations/{thread_id}` | 删除单个会话（级联删消息） | ⚠️ 501 |
| `GET` | `/api/v1/conversations/{thread_id}` | 会话详情（消息全文 + 工具调用 + 关联报告） | ⚠️ 501 |
| `GET` | `/api/v1/conversations/{thread_id}/export` | 导出会话（Markdown / JSON，可下载） | ⚠️ 501 |

### datahub（8 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/api/v1/datahub/bom-integrity` | BOM 层级完整性（T1→T2→T3 缺层/孤儿料号/版本冲突） | ✅ |
| `GET` | `/api/v1/datahub/catalog` | 数据资产目录（表/测量/标签 的字段、行数、字典枚举） | ✅ |
| `GET` | `/api/v1/datahub/consistency` | 跨库一致性校验（同名实体在 MySQL/Influx/Neo4j 的计数比对） | ✅ |
| `GET` | `/api/v1/datahub/govern` | 数据治理总览（四类规则各自通过率与不达标明细） | ✅ |
| `POST` | `/api/v1/datahub/import` | 批量导入登记（校验 CSV 表头/类型后写入 landing 区，不碰 MES 库） | ⚠️ 501 |
| `GET` | `/api/v1/datahub/ingest` | 数据接入概览（四源：MySQL / InfluxDB / Neo4j / 文件） | ✅ |
| `GET` | `/api/v1/datahub/service` | 能力服务清单（已登记端点 + 用途 + 鉴权要求） | ✅ |
| `GET` | `/api/v1/datahub/ts-continuity` | 时序连续性（按设备×参数找断点与缺采样窗口） | ✅ |

### equipment（10 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/api/v1/equipment/downtime/summary` | 非计划停机汇总（按设备/产线/根因三分类） | ⚠️ 501 |
| `GET` | `/api/v1/equipment/fmea` | 设备相关失效模式 | ⚠️ 501 |
| `GET` | `/api/v1/equipment/health` | 设备健康度（latest + tempTrend + healthTrend） | ✅ |
| `GET` | `/api/v1/equipment/health/snapshot` | 健康度历史快照序列 | ⚠️ 501 |
| `GET` | `/api/v1/equipment/list` | 设备台账（含标定周期与最近标定日） | ⚠️ 501 |
| `GET` | `/api/v1/equipment/maintenance/window` | 最优维护窗口建议 | ⚠️ 501 |
| `GET` | `/api/v1/equipment/{code}/drift` | 单设备参数漂移（窗口均值对比 + 线性拟合斜率） | ⚠️ 501 |
| `GET` | `/api/v1/equipment/{code}/health` | 单设备健康度明细 | ⚠️ 501 |
| `GET` | `/api/v1/equipment/{code}/leadtime` | 单设备预警提前量 | ⚠️ 501 |
| `GET` | `/api/v1/equipment/{code}/ts-anomaly` | 单设备时序异常 | ⚠️ 501 |

### fmea（3 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/api/v1/fmea/list` | FMEA 失效模式清单（含 S/O/D/RPN 与四维分类） | ✅ |
| `GET` | `/api/v1/fmea/{fm_id}` | 单条失效模式详情 | ⚠️ 501 |
| `POST` | `/api/v1/fmea/{fm_id}/writeback` | 案例回流 PFMEA | ⚠️ 501 |

### graph（5 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/api/v1/graph/node/{label}/{node_id}` | 单节点详情（属性 + 一跳邻居） | ⚠️ 501 |
| `GET` | `/api/v1/graph/overview` | 图谱概览（节点/关系计数与类型分布） | ⚠️ 501 |
| `GET` | `/api/v1/graph/path` | 最短路径查询 | ⚠️ 501 |
| `POST` | `/api/v1/graph/query` | Cypher 只读查询（写子句一律 400） | ⚠️ 501 |
| `GET` | `/api/v1/graph/trace` | 图谱追溯（VIN/批次/点位/设备 四选一，hops 1–5） | ⚠️ 501 |

### inspect（15 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/api/v1/inspect/alarms` | 巡检告警实例列表 | ✅ |
| `GET` | `/api/v1/inspect/alarms/{alarm_id}` | 巡检告警详情 | ✅ |
| `POST` | `/api/v1/inspect/alarms/{alarm_id}/ack` | 确认告警 | ✅ |
| `POST` | `/api/v1/inspect/alarms/{alarm_id}/close` | 人工闭环告警 | ✅ |
| `POST` | `/api/v1/inspect/alarms/{alarm_id}/dispatch` | 派单（生成整改工单） | ✅ |
| `POST` | `/api/v1/inspect/alarms/{alarm_id}/mute` | 静默告警 N 分钟 | ✅ |
| `GET` | `/api/v1/inspect/overview` | 巡检总览 | ✅ |
| `GET` | `/api/v1/inspect/plans` | 巡检计划列表 | ✅ |
| `PATCH` | `/api/v1/inspect/plans/{task_id}` | 修改巡检计划（cron / 启停 / 阈值） | ✅ |
| `POST` | `/api/v1/inspect/plans/{task_id}/run` | 立即执行一次巡检 | ✅ |
| `POST` | `/api/v1/inspect/run-all` | 一键执行全部启用中的计划 | ✅ |
| `GET` | `/api/v1/inspect/runs` | 巡检执行台账 | ✅ |
| `GET` | `/api/v1/inspect/runs/latest` | 每个计划最近一次的批次 | ✅ |
| `GET` | `/api/v1/inspect/scheduler` | 调度器运行状态 | ✅ |
| `GET` | `/api/v1/inspect/stats` | 告警实例计数 | ✅ |

### iqc（3 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/api/v1/iqc/list` | IQC 检验记录列表 | ✅ |
| `GET` | `/api/v1/iqc/stats` | IQC 统计（合格率 / 按供应商 / 按检验项 / 按料号 Pareto） | ✅ |
| `GET` | `/api/v1/iqc/{inspect_no}` | 单条 IQC 检验详情 | ✅ |

### kb（7 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/api/v1/kb/documents` | 文档列表（元数据 + 解析/分片状态） | ⚠️ 501 |
| `POST` | `/api/v1/kb/documents/{doc_id}/chunk` | 分片（默认 800 字/片，保留章节路径） | ⚠️ 501 |
| `GET` | `/api/v1/kb/documents/{doc_id}/download` | 下载原始文件 | ⚠️ 501 |
| `POST` | `/api/v1/kb/documents/{doc_id}/parse` | 解析文档（保留章节层级，OCR 降级） | ⚠️ 501 |
| `GET` | `/api/v1/kb/documents/{doc_id}/preview` | 在线预览（章节树 + 高亮 + 锚点） | ⚠️ 501 |
| `GET` | `/api/v1/kb/search` | 知识检索（关键词命中，返回高亮片段） | ⚠️ 501 |
| `POST` | `/api/v1/kb/upload` | 上传知识文档（按 SHA-256 幂等） | ⚠️ 501 |

### knowledge（3 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/api/v1/knowledge/cases` | 失效分析知识库（现象-根因-措施-验证） | ⚠️ 501 |
| `GET` | `/api/v1/knowledge/ontology` | 本体定义（11 类实体 + 5 类关系） | ⚠️ 501 |
| `GET` | `/api/v1/knowledge/package` | 知识库全量包（图谱 + 分类 + 统计 + FMEA） | ✅ |

### oee（4 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/api/v1/oee/availability` | 可用率代理（在线时长/理论时长） | ⚠️ 501 |
| `GET` | `/api/v1/oee/gaps` | 数据缺口清单（算 OEE 还缺哪些字段） | ⚠️ 501 |
| `GET` | `/api/v1/oee/plan-vs-actual` | 计划 vs 实际产量 | ⚠️ 501 |
| `GET` | `/api/v1/oee/readiness` | OEE 就绪度（三代理指标 + 缺口清单） | ⚠️ 501 |

### overview（1 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/api/v1/overview/kpi` | 总览 KPI | ✅ |

### ping（1 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/api/v1/ping` | v1 路由树自检（不返 501） | ✅ |

### qa（5 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `POST` | `/api/v1/qa/ask` | 提问（同步返回完整答复） | ✅ |
| `POST` | `/api/v1/qa/feedback` | 答复质量反馈 | ✅ |
| `GET` | `/api/v1/qa/health` | 问答链路自检 | ✅ |
| `POST` | `/api/v1/qa/stream` | 提问（SSE 流式，13 种事件） | ✅ |
| `GET` | `/api/v1/qa/suggestions` | 推荐问句 | ✅ |

### rectify（8 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `POST` | `/api/v1/rectify` | 新建整改工单（工单号自动续接） | ✅ |
| `GET` | `/api/v1/rectify/list` | 整改工单列表 | ✅ |
| `GET` | `/api/v1/rectify/stats` | 闭环统计（含 AC-11 判定） | ✅ |
| `GET` | `/api/v1/rectify/{rw_no}` | 工单详情（含时间线 events[]） | ✅ |
| `PATCH` | `/api/v1/rectify/{rw_no}` | 更新工单（分派/改期/改措施） | ✅ |
| `POST` | `/api/v1/rectify/{rw_no}/close` | 关闭工单（回流画像与知识库） | ✅ |
| `POST` | `/api/v1/rectify/{rw_no}/feedback` | 整改反馈 | ✅ |
| `POST` | `/api/v1/rectify/{rw_no}/verify` | 效果验证 | ✅ |

### release（4 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/api/v1/release/acceptance` | 验收指标 AC-01~12 | ⚠️ 501 |
| `GET` | `/api/v1/release/cases` | 测试用例 TC-01~15 | ⚠️ 501 |
| `GET` | `/api/v1/release/gt` | 真值用例 GT-01~05 | ⚠️ 501 |
| `GET` | `/api/v1/release/regression` | 回归自检汇总 | ⚠️ 501 |

### reports（3 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/api/v1/reports` | 报告列表 | ⚠️ 501 |
| `GET` | `/api/v1/reports/{report_id}` | 报告详情 | ⚠️ 501 |
| `GET` | `/api/v1/reports/{report_id}/download` | 下载报告文件 | ⚠️ 501 |

### spc（12 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/api/v1/spc/capability/dashboard` | 能力看板（分布直方图 + TOP/BOTTOM + 趋势） | ⚠️ 501 |
| `GET` | `/api/v1/spc/capability/list` | 全部点位 Cpk/Cmk 能力表 | ⚠️ 501 |
| `GET` | `/api/v1/spc/cpk` | 单点位 Cpk | ✅ |
| `GET` | `/api/v1/spc/events` | 判异事件列表（三档） | ⚠️ 501 |
| `GET` | `/api/v1/spc/events/{spc_id}` | 判异事件详情 | ⚠️ 501 |
| `POST` | `/api/v1/spc/events/{spc_id}/verify` | 判异确认/误报标记 | ⚠️ 501 |
| `GET` | `/api/v1/spc/limits` | 全部点位控制限 | ⚠️ 501 |
| `GET` | `/api/v1/spc/limits/{point}` | 单点位控制限明细 | ⚠️ 501 |
| `PUT` | `/api/v1/spc/limits/{point}/lock` | 锁定/解锁控制限 | ⚠️ 501 |
| `POST` | `/api/v1/spc/limits/{point}/recalc` | 重算控制限（仅 admin） | ⚠️ 501 |
| `GET` | `/api/v1/spc/package` | SPC 数据包（前端一次拉取） | ✅ |
| `GET` | `/api/v1/spc/series` | 单点位时序 | ✅ |

### supplier（23 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/api/v1/supplier/alert-rules` | 预警规则字典（阈值可配置） | ✅ |
| `GET` | `/api/v1/supplier/alerts` | 预警列表（含推送对象与联动工单） | ✅ |
| `POST` | `/api/v1/supplier/alerts/{alert_id}/dispatch` | 预警推送/派单 | ✅ |
| `GET` | `/api/v1/supplier/dimensions` | 评分维度与权重定义 | ✅ |
| `GET` | `/api/v1/supplier/exposure` | 来料暴露量分析 | ✅ |
| `GET` | `/api/v1/supplier/list` | 供应商主数据清单 | ✅ |
| `GET` | `/api/v1/supplier/profile` | 质量画像全量快照 | ✅ |
| `POST` | `/api/v1/supplier/recompute` | 重算评分卡（admin） | ✅ |
| `GET` | `/api/v1/supplier/risk/distribution` | 风险分布 | ✅ |
| `GET` | `/api/v1/supplier/scorecards` | 六维评分卡清单 | ✅ |
| `POST` | `/api/v1/supplier/spc/recompute` | 重算供应商 SPC（admin） | ✅ |
| `GET` | `/api/v1/supplier/spc/violations` | SPC 判异清单（R1–R8） | ✅ |
| `GET` | `/api/v1/supplier/t1/profiles` | T1 六维画像清单（红/黄/绿） | ✅ |
| `GET` | `/api/v1/supplier/t1/summary` | T1 画像汇总（色带/评级/六维均分） | ✅ |
| `POST` | `/api/v1/supplier/t1/recompute` | 重算 T1 画像（幂等，admin） | ✅ |
| `GET` | `/api/v1/supplier/t1/{code}` | T1 画像卡（六维 + 变更/索赔明细） | ✅ |
| `GET` | `/api/v1/supplier/t1/{code}/trend` | T1 画像趋势 | ✅ |
| `GET` | `/api/v1/supplier/{code}` | 单供应商详情 | ✅ |
| `GET` | `/api/v1/supplier/{code}/penetration` | 子供应商分数穿透 | ✅ |
| `GET` | `/api/v1/supplier/{code}/scorecard` | 评分卡（六维明细） | ✅ |
| `GET` | `/api/v1/supplier/{code}/spc` | SPC 控制图与判异 | ✅ |
| `GET` | `/api/v1/supplier/{code}/spc/series` | 单册控制图绘图数据 | ✅ |
| `GET` | `/api/v1/supplier/{code}/trend` | 指标趋势 | ✅ |

### trace（7 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/api/v1/trace/bom` | 多级 BOM 展开（T1→T2→T3） | ⚠️ 501 |
| `POST` | `/api/v1/trace/evidence` | 追溯存证（SHA-256 写 jac_evidence） | ⚠️ 501 |
| `GET` | `/api/v1/trace/impact` | 影响面评估 | ⚠️ 501 |
| `GET` | `/api/v1/trace/links` | 追溯关系明细 | ⚠️ 501 |
| `GET` | `/api/v1/trace/lot/{lot}` | 按批次反查车辆与物料链 | ✅ |
| `GET` | `/api/v1/trace/package` | 追溯数据包 | ✅ |
| `GET` | `/api/v1/trace/{vin}` | 按 VIN 正向追溯 | ✅ |

### ts（3 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/api/v1/ts/points` | 点位清单（带全量统计与可统计性判定） | ✅ |
| `GET` | `/api/v1/ts/samples` | 曲线读数（原始或服务端降采样） | ✅ |
| `GET` | `/api/v1/ts/sources` | 时序数据源清单 | ✅ |

### usage（4 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/api/v1/usage/efficiency` | 效能指标 | ⚠️ 501 |
| `GET` | `/api/v1/usage/pricing` | 模型价目表 | ⚠️ 501 |
| `GET` | `/api/v1/usage/requests` | HTTP 请求日志（含 P95） | ⚠️ 501 |
| `GET` | `/api/v1/usage/summary` | 用量总览（tokens / 成本） | ⚠️ 501 |

---

### 非 v1 端点（8 个）

| 方法 | 路径 | 说明 | 实现 |
|---|---|---|---|
| `GET` | `/health` | 健康检查（`?deep=1` 深度） | ✅ |
| `GET` | `/meta` | 元信息 + 口径铁律 | ✅ |
| `GET` | `/dict/{name}` | 字典 / 配置文件原文 | ✅ |
| `GET` | `/skills` | 16 个技能清单 | ✅ |
| `GET` | `/download` | 白名单目录文件下载 | ✅ |
| `POST` | `/chat` | Agent 对话（同步） | ✅ |
| `POST` | `/chat/stream` | Agent 对话（SSE，13 种事件） | ✅ |
| `GET` | `/chat/health` | 对话链路自检 | ✅ |

---

## 附录 C：快速验证命令

```bash
B=http://127.0.0.1:8012

# 契约完整
curl -s $B/api/v1/ping | python -m json.tool

# 包络形状
curl -s "$B/api/v1/overview/kpi" | python -c "
import json,sys; d=json.load(sys.stdin)
print('code', d['code'], '| meta keys', sorted(d['meta']))"

# 错误包络（故意传坏点位）
curl -s "$B/api/v1/spc/cpk?point=P-999" | python -m json.tool

# 501 语义
curl -s -o /dev/null -w '%{http_code}\n' "$B/api/v1/spc/limits"      # 期望 501

# SSE
curl -N -X POST $B/api/v1/qa/stream -H 'Content-Type: application/json' \
  -d '{"question":"LH-09 最近 90 天 Cpk 是否达标？"}'

# count 核对
curl -s $B/api/v1/ping | python -c "
import json,sys; d=json.load(sys.stdin)['data']
print('endpoints', d['n_endpoints'], 'modules', d['n_modules'], 'missing', d['missing'])"
```

---

*本文档依据运行实例的 `openapi.json` 与源码逐条核对生成。若与代码不一致，以代码为准，并请修正本文。*
