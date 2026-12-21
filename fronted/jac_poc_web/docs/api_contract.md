# 后端业务接口契约（车门拧紧工艺质量 + 设备预测性维护）

前端唯一取数入口是 `src/api/index.js`，**全部数据来自后端真实接口**（`/api/v1/*`），
不存在 mock 数据包或双模式切换。`.env` 的 `VITE_API_BASE` 控制地址前缀：
留空走 `vite.config.js` 的 `/api` 代理（开发态指向 `http://127.0.0.1:8012`），
生产态由网关/Nginx 转发。

业务口径以根目录 `docs/车门拧紧域数据契约.md` 为准；涂装数据仅用于设备预测性维护（PdM）模块。本文件只描述 HTTP 形状。

## 通用约定

- 基础地址：`VITE_API_BASE`（如 `http://127.0.0.1:8012`）。
- 成功信封：`{ "code": 0, "data": <payload>, "message": "", "meta": { "query_ms", "ts", "trace_id", "timezone" } }`。
- 失败：HTTP 4xx/5xx，`data` 恒为 `null`，`error` 里带 `code/symbol/message/hint/detail`；
  `src/api/http.js` 统一转成 `ApiError`。
- 时间：`Asia/Shanghai` 本地时间，字符串 `YYYY-MM-DD HH:mm:ss`。
- 空值：一律真正的 `null`（不是字面量 `"\N"`）。

## 接口清单

| 方法 | 路径 | 前端函数 | 返回结构（`data` 本体） |
|---|---|---|---|
| GET | `/api/v1/overview/kpi` | `getOverview()` | `{vehicles, paintRecords, okCount, nokCount, okRate(0–100), defectCount, defectTop[{code,count}], spc{total,levels{红灯,判异,预警}}, rwClosed, rwOpen, minHealth, worstEquipment{code,score,metric,current,threshold,cause,confidence,date}, healthDate, cpkAvg, cpkLow{point:val}, cpkLowCount, cpkGrade, worstCpk, cpkWindow, dailyTrend[{date,total,nok}], trendWindow, lines[{name,value}], linesUnit, window, filters, generatedAt}` |
| GET | `/api/v1/spc/package` | `getSpcPackage()` | `{limits{point:{ucl,cl,lcl,part,station,equipment,crit,unit,process,limitsValid,source,sclUcl,sclCl,sclLcl,sclN}}, series{point:[[ts,value,"OK"\|"NOK"]]}, cpk{point:val}, cpkBasis{point:"within"\|"overall"}, events[{id,point,rule,time,value,level,vin,param,chart,lcl,cl,ucl,disposition}], eventStats, cpkWindow, seriesWindow, cpkAvg, cpkLow, cpkGrade, limitsSource, pointCount, generatedAt}` |
| GET | `/api/v1/spc/series?point=DT-FH-01` | `getSpcSeries()` | `{point, part, station, equipment, crit, target, lsl, usl, unit, series[[ts,value,status]], n, trend{min,max,mean,first,last,nok}, start, stop, dataStart, dataStop}` |
| GET | `/api/v1/spc/cpk?point=DT-FH-01` | `getCpk()` | `{point, n, mean, sd, sdWithin, min, max, nok, lsl, usl, target, cp, cpk, pp, ppk, index, basis, grade, acceptable, window, threshold}` |
| GET | `/api/v1/alarm/list` | `getAlarms()` | `[{id, level, source, title, time, point, status, rootCause?{dim,cause,certainty,evidence,supplier,level,abnormal}, trace?{batch,chain[],equipment,affected,conclusion,conclusionRedacted}, action?{rw,dept,person,measure,result,plan,actual,closed}}]` |
| GET | `/api/v1/alarm/{id}` | `getAlarmDetail()` | 单条告警（含 `rootCause/trace/action` 穿透） |
| GET | `/api/v1/trace/package` | `getTracePackage()` | `{lots[{lot,materialNo,material,level,supplierCode,supplier,flag,vehicles,records,equipment[],first,last}], batchChain{lot:["名称\|说明\|warn"]}, vehicles[{vin,model,config,color,date,shift,status,lot,total,nok,ok,defects[]}], links[] , stats{lots,vehicles,records,links,defectVehicles,nokVehicles}, filters, generatedAt}` |
| GET | `/api/v1/trace/{vin}` | `traceByVin()` | `{vin,found,vehicle{vin,model,color,config,produce_date},lots[],materials[],suppliers[],defects[],points[{point,part,station,equipment,process,unit,time,value,target,lsl,usl,status,error,lot}],equipment[],steps[],stats{points,nok,defects,equipment,lots},generatedAt}` |
| GET | `/api/v1/trace/lot/{lot}` | `traceByLot()` | `{lot,info,chain[],vehicles[],materials[],suppliers[],equipment[],stats{vehicles,nokVehicles,nokRecords,shown,truncated,defects,defectsPartial}}` |
| GET | `/api/v1/supplier/profile` | `getSuppliers()` | `{dates[], snapshots{date:[{code,name,level,abnormal,spc,vin,stop,rpn,score,risk}]}}` |
| GET | `/api/v1/equipment/health` | `getEquipment()` | `{snapshotDate, dates[], latest[{equipment,name,line,type,station,score,metric,unit,current,threshold,ratio,exceeded,window,maintain,cause,confidence,date}], healthTrend[{date,score,score14}], tempTrend[{date,value}], focus, thresholds{temp,tempUnit,unit}, stats{equipment,snapshots,min,max,avg,exceeded}}` |
| GET | `/api/v1/knowledge/package` | `getKnowledge()` | `{stats{中文展示名:计数}, categories[], nodes[{id,name,category,symbolSize,label,key,...}], links[{source,target,type}], fmea[{id,process,equipment,mode,cause,dim,effect,s,o,d,rpn,detect,control,history}], dims[], counts{nodes,links,byCategory}, filters, generatedAt}` |
| GET | `/api/v1/rectify/list` | `getRectify()` | `[{rw,source,problem,dept,person,create,plan,actual,status,verify,kb}]` |
| GET | `/api/v1/iqc/list` | `getIqc()` | IQC 来料检验单（界面临时未展示，二期启用） |
| POST | `/api/v1/qa/ask` | `askQuestion()` | body `{question, history?, thread_id?, attachments?}` → `{answer, engine, persisted, ...}` |
| POST | `/api/v1/qa/stream` | `askQuestionStream()` | SSE：`status / log / tool_start / tool_end / subagent_start / subagent_end / attachment_parse / token / full_text / done / error` |
| GET | `/api/v1/qa/suggestions` | `getQaSuggests()` | `{items:[{id,domain,text,reason}], total, domains[]}` |

## 与存储的对应关系

| 接口域 | 数据源 |
|---|---|
| overview / spc / trace / supplier / iqc / rectify | MySQL `jac_paint_mes`（历史库名；车门拧紧 MES 业务表，24 张） |
| 会话 / 巡检 / 画像归档 | MySQL `jac_paint_agent`（历史库名） |
| 设备时序 / 采集点数 | TDengine `paint_ts`（设备预测性维护专用，`st_equip_metric` 等） |
| knowledge 图谱 | 车门拧紧图谱（`conf/door_tightening_graph.json` 同步至 Neo4j；涂装 `Paint*` 旧图谱禁止查询） |
| 规格限 / 参数点字典 | `conf/tightening_limits.json` / `conf/jac_spec_limits.json` / `dict/point_dictionary.json` |

## 联调步骤

1. 启动后端（默认 `http://127.0.0.1:8012`）并确认 `GET /api/v1/overview/kpi` 返回 `code: 0`。
2. 前端 `npm run dev`：`.env` 的 `VITE_API_BASE` 留空时经 `vite.config.js` 的 `/api` 代理访问后端；
   跨域部署时把 `VITE_API_BASE` 设为后端地址。
3. 逐页核对 `/overview`、`/spc`、`/trace`、`/rootcause` 的字段与页面文案。
