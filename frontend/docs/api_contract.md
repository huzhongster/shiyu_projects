# 后端业务接口契约（POC 看板）

前端唯一取数入口是 `src/api/index.js`。`.env` 中 `VITE_API_MODE=mock` 时读本地 mock 数据包；改为 `http` 后按下表调真实后端。**后端只需按此契约返回数据，前端零改动切换。**

## 通用约定

- 基础地址：`VITE_API_BASE`（如 `http://127.0.0.1:8030`），建议同时支持 `{ "code": 0, "data": …, "message": "" }` 信封格式——前端会自动拆包；直接返回裸 JSON 也兼容。
- 错误：HTTP 非 2xx 或信封 `code != 0/200` 会被包装为 `ApiError`，页面 toast/降级处理。
- 鉴权预留：`src/api/http.js` 的 `request()` 中可加 `Authorization: Bearer <token>` 头。

## 接口清单

| 方法 | 路径 | 前端函数 | 返回结构（= mock 数据结构） |
|---|---|---|---|
| GET | `/api/v1/overview/kpi` | `getOverview()` | `{vehicles, tightenRecords, okRate, nokCount, defectCount, spc:{levels,total}, rwClosed, rwOpen, minHealth, cpkAvg, cpkLow{}, dailyTrend[], lines[]}` |
| GET | `/api/v1/spc/package` | `getSpcPackage()` | `{limits{point:{ucl,cl,lcl,part,station}}, cpk{point:val}, series{point:[[ts,value,status]]}, events[]}`（POC 全量约 2MB） |
| GET | `/api/v1/spc/series?point=&start=&end=` | `getSpcSeries()` | 单点分页时序（**推荐二期替换全量包**） |
| GET | `/api/v1/spc/cpk?point=` | `getCpk()` | `{point, cpk, n, mean, sd}` |
| GET | `/api/v1/alarm/list` | `getAlarms()` | `[{id, level, title, time, point, source, status, rootCause?{dim,certainty,supplier,cause,evidence}, trace?{batch,chain[],equipment,affected,conclusion}, action?{rw,dept,measure,result,closed}}]` |
| GET | `/api/v1/alarm/{id}` | `getAlarmDetail()` | 单条告警（含 rootCause/trace/action 穿透） |
| GET | `/api/v1/trace/package` | `getTracePackage()` | `{vehicles[{vin,config,color,date,shift,lot,nok,defects[]}], batchChain{lot:[[name,desc,warn?]]}, links[]}` |
| GET | `/api/v1/trace/{vin}` | `traceByVin()` | 单台车五层链路（反向追溯主接口） |
| GET | `/api/v1/trace/lot/{lot}` | `traceByLot()` | 批次下 VIN 清单（正向追溯/召回） |
| GET | `/api/v1/supplier/profile` | `getSuppliers()` | `{dates[], snapshots{date:[{code,name,level,abnormal,spc,vin,stop,rpn,score,risk}]}}` |
| GET | `/api/v1/equipment/health` | `getEquipment()` | `{latest[{equipment,score,metric,current,threshold,window,maintain,cause,confidence,date}], tempTrend[], healthTrend[]}` |
| GET | `/api/v1/knowledge/package` | `getKnowledge()` | `{categories[], nodes[], links[], stats{}, fmea[{id,process,mode,cause,effect,dim,s,o,d,rpn,detect,control,freq}]}` |
| GET | `/api/v1/rectify/list` | `getRectify()` | `[{rw,source,problem,dept,person,create,plan,actual,status,verify,kb}]` |
| GET | `/api/v1/iqc/list` | `getIqc()` | IQC 来料检验单（界面临时未展示，二期启用） |
| POST | `/api/v1/qa/ask` | `askQuestion()` | body `{question}` → `{answer}`（RAG/大模型；mock 模式下由前端规则引擎本地推演） |

## 与存储的对应关系

| 接口域 | 数据源 |
|---|---|
| overview / rectify / trace / supplier / iqc | MySQL `jac_poc_mes`（见 `../poc_demo_data/sql/01_mysql_ddl.sql`） |
| spc 时序 / equipment 温度趋势 | InfluxDB `poc_ts`（见 `../poc_demo_data/docs/influxdb_design.md`） |
| knowledge 图谱 | Neo4j（见 `../poc_demo_data/sql/03_neo4j_schema.cypher`） |
| alarm | 后端聚合 MySQL + 规则引擎输出 |

## 联调步骤

1. 后端实现上表接口（可先只实现 `overview/kpi` 逐域灰度）。
2. `.env` 改 `VITE_API_MODE=http`、`VITE_API_BASE=<后端地址>`；跨域可在 `vite.config.js` 打开 `server.proxy`。
3. `npm run dev` 验证；逐域比对页面数据与 mock 是否一致。
