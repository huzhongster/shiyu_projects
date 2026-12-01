/**
 * 业务数据 API 层（前端唯一取数入口）
 *
 * **全部数据来自后端真实业务接口**（`/api/v1/*`），前端不再持有任何 mock 数据包。
 * 地址前缀由 `.env` 的 `VITE_API_BASE` 控制：开发态留空走 `vite.config.js` 的
 * `/api` 代理，生产态填后端域名。
 *
 * 接口契约见 docs/api_contract.md：后端返回 `{code, data, message, meta}`，
 * `http.js` 负责拆包，故本层拿到的就是 `data` 本体。
 *
 * 约定：组件**不直接 fetch**，一律经由本文件导出的函数。
 */
import { httpDelete, httpDownload, httpGet, httpPatch, httpPost, httpStream, httpUpload } from './http';

export { ApiError, pageMeta } from './http';

/** Agent 链路可能跑 10–30s，问答接口单独放宽超时 */
const LONG_TIMEOUT = 90000;
/** 列表接口后端硬上限 page_size<=200，超了直接 400，前端自己夹住 */
const MAX_PAGE = 200;
const clampPage = (params) => {
  const p = { ...(params || {}) };
  if (p.page_size != null) p.page_size = Math.min(Number(p.page_size) || 20, MAX_PAGE);
  return p;
};

/* ---------------- 总览驾驶舱 ---------------- */
export const getOverview = (params) => httpGet('/api/v1/overview/kpi', params);

/* ---------------- SPC / CPK ---------------- */
/**
 * SPC 数据包：limits / cpk / series(按点位) / events。
 * `include_series=0` 只取规格限与 Cpk，点位曲线另用 getSpcSeries 拉。
 */
export const getSpcPackage = (params) =>
  httpGet('/api/v1/spc/package', { include_series: 0, ...(params || {}) });
export const getSpcSeries = (point, params) =>
  httpGet('/api/v1/spc/series', { point, ...(params || {}) });
export const getCpk = (point) => httpGet('/api/v1/spc/cpk', { point });

/* ---------------- 报警 ---------------- */
export const getAlarms = (params) => httpGet('/api/v1/alarm/list', params);
export const getAlarmStats = (params) => httpGet('/api/v1/alarm/stats', params);
export const getAlarmDetail = (id, params) =>
  httpGet('/api/v1/alarm/' + encodeURIComponent(id), params);

/* ---------------- 追溯 ---------------- */
export const getTracePackage = (params) => httpGet('/api/v1/trace/package', params);
export const traceByVin = (vin) =>
  httpGet('/api/v1/trace/' + encodeURIComponent(String(vin).trim()));
export const traceByLot = (lot) =>
  httpGet('/api/v1/trace/lot/' + encodeURIComponent(String(lot).trim()));

/* ---------------- 供应商画像 ---------------- */
export const getSuppliers = (params) => httpGet('/api/v1/supplier/profile', params);
export const getSupplierAlerts = (params) => httpGet('/api/v1/supplier/alerts', params);
export const getSupplierDetail = (code) =>
  httpGet('/api/v1/supplier/' + encodeURIComponent(code));
export const getSupplierTrend = (code) =>
  httpGet('/api/v1/supplier/' + encodeURIComponent(code) + '/trend');

/* 画像深化（V4 1.4.4 / 1.4.5）：六维评分卡、穿透、SPC 控制图、预警规则字典 */
export const getSupplierList = (params) => httpGet('/api/v1/supplier/list', params);
export const getSupplierScorecards = (params) =>
  httpGet('/api/v1/supplier/scorecards', clampPage({ page_size: 50, ...(params || {}) }));
/** 六维定义（权重 + 指标清单），雷达图与表头直接用 */
export const getSupplierDimensions = (params) =>
  httpGet('/api/v1/supplier/dimensions', params);
/** 单家评分卡：dimensions[].indicators[] 带指标值、得分、权重 */
export const getSupplierScorecard = (code, params) =>
  httpGet('/api/v1/supplier/' + encodeURIComponent(code) + '/scorecard', params);
/** 子供应商分数穿透：自身 75% + 子件 25% */
export const getSupplierPenetration = (code, params) =>
  httpGet('/api/v1/supplier/' + encodeURIComponent(code) + '/penetration', params);
export const getSupplierRiskDistribution = (params) =>
  httpGet('/api/v1/supplier/risk/distribution', params);
/** 受影响的 VIN / 工单敞口（风险传导面） */
export const getSupplierExposure = (params) => httpGet('/api/v1/supplier/exposure', params);

/* 供应商 SPC：控制限冻结在基线期，判异期只做比对 */
export const getSupplierSpc = (code, params) =>
  httpGet('/api/v1/supplier/' + encodeURIComponent(code) + '/spc', params);
/** 单册控制图绘图数据：{code, materialNo, metricCode, book, points[], runs[], violations[]} */
export const getSupplierSpcSeries = (code, params) =>
  httpGet('/api/v1/supplier/' + encodeURIComponent(code) + '/spc/series', params);
export const getSupplierSpcViolations = (params) =>
  httpGet('/api/v1/supplier/spc/violations', params);
export const recomputeSupplierSpc = (params) =>
  httpPost('/api/v1/supplier/spc/recompute', null, { params, timeout: LONG_TIMEOUT });
export const recomputeSupplierScore = (params) =>
  httpPost('/api/v1/supplier/recompute', null, { params, timeout: LONG_TIMEOUT });

/** 预警规则字典：{items:[{code,name,dim,metric,op,level,target,push}], summary} */
export const getSupplierAlertRules = (params) =>
  httpGet('/api/v1/supplier/alert-rules', params);
/** 派单：create_ticket=1 同时生成整改工单（RW 号回写预警记录） */
export const dispatchSupplierAlert = (alertId, params) =>
  httpPost('/api/v1/supplier/alerts/' + encodeURIComponent(alertId) + '/dispatch', null, {
    params,
  });

/* T1 级供应商质量画像（六维：来料合格率/过程能力/交付履约/整改及时率/变更频次/索赔） */
/** 画像卡列表（红→黄→绿排序），meta.stats 带红/黄/绿分布 */
export const getSupplierT1Profiles = (params) =>
  httpGet('/api/v1/supplier/t1/profiles', clampPage({ page_size: 50, ...(params || {}) }));
/** 汇总：红/黄/绿家数、等级分布、一票否决数、六维均分、最差 N 家 */
export const getSupplierT1Summary = (params) =>
  httpGet('/api/v1/supplier/t1/summary', params);
/** 单家 T1 画像：六维得分 + 指标 + 过程能力快照 + 变更/索赔明细 + 子件穿透 */
export const getSupplierT1Profile = (code, params) =>
  httpGet('/api/v1/supplier/t1/' + encodeURIComponent(code), params);
/** 单家 T1 历史走势（近 days 天快照点） */
export const getSupplierT1Trend = (code, params) =>
  httpGet('/api/v1/supplier/t1/' + encodeURIComponent(code) + '/trend', params);
export const recomputeSupplierT1 = (params) =>
  httpPost('/api/v1/supplier/t1/recompute', null, { params, timeout: LONG_TIMEOUT });

/* ---------------- 设备预测性维护 ---------------- */
export const getEquipment = (params) => httpGet('/api/v1/equipment/health', params);

/* ---------------- 知识库 / 图谱 ---------------- */
export const getKnowledge = (params) => httpGet('/api/v1/knowledge/package', params);
export const getFmeaList = (params) => httpGet('/api/v1/fmea/list', params);

/* ---------------- 整改工单 ---------------- */
/** 后端默认 page_size=50，MES 工单 + 归档工单 UNION 后会超，显式拉满 200 */
export const getRectify = (params) =>
  httpGet('/api/v1/rectify/list', clampPage({ page_size: MAX_PAGE, ...(params || {}) }));
export const getRectifyStats = (params) => httpGet('/api/v1/rectify/stats', params);
export const getRectifyDetail = (rwNo) =>
  httpGet('/api/v1/rectify/' + encodeURIComponent(rwNo));

/* ---------------- IQC 来料检验 ---------------- */
export const getIqc = (params) => httpGet('/api/v1/iqc/list', params);
export const getIqcStats = (params) => httpGet('/api/v1/iqc/stats', params);

/* ---------------- 数据中台（接入 / 治理 / 服务） ---------------- */
const DATAHUB_PATH = {
  ingest: '/api/v1/datahub/ingest',
  govern: '/api/v1/datahub/govern',
  service: '/api/v1/datahub/service',
  consistency: '/api/v1/datahub/consistency',
  bom: '/api/v1/datahub/bom-integrity',
  ts: '/api/v1/datahub/ts-continuity',
  catalog: '/api/v1/datahub/catalog',
};
/** sub ∈ ingest | govern | service（DataHub.vue 的三个页签） */
export const getDataHub = (sub, params) =>
  httpGet(DATAHUB_PATH[sub] || DATAHUB_PATH.ingest, params);

/* ---------------- 数据底座（时序点位：源 → 点位网格 → 单点曲线） ----------------
 * 与 `/datahub/*` 的分工：
 *   `/datahub/*` 回答「治理得怎么样」（校验通过率、接入规模、服务清单）；
 *   `/ts/*`      回答「到底有哪些点位、每个点位现在长什么样」。
 * 三个接口的参数用**后端原样的 snake_case**（`max_points` / `with_status`），
 * 不做驼峰转换 —— 少一层映射就少一处前后端漂移。
 */
/** 三个数据源（拧紧/设备/环境）的系列数、读数、时间跨度；时序库连不上时仍 200 且 available=false */
export const getTsSources = (params) => httpGet('/api/v1/ts/sources', params);
/** 点位网格：source=tightening|tool|env，可选 group / keyword / live=0（跳过现查统计） */
export const getTsPoints = (params) => httpGet('/api/v1/ts/points', params);
/**
 * 单条曲线的读数 + 窗口统计。
 * @param {object} params source / entity / param / start / end / days /
 *   profile(raw|decimated) / max_points / with_status
 */
export const getTsSamples = (params, opts) =>
  httpGet('/api/v1/ts/samples', params, opts);

/* ---------------- 知识问答（Agent + SQL 兜底） ---------------- */
/** 返回 {answer, engine:'agent'|'fallback', domain, elapsedMs, ...}（非流式，保留给脚本/对比） */
export const askQuestion = (question, extra) =>
  httpPost('/api/v1/qa/ask', { question, ...(extra || {}) }, { timeout: LONG_TIMEOUT });
/**
 * 流式提问（SSE）：`onEvent` 逐帧回调，帧 `type` 为
 * `status | token | tool_start | tool_end | subagent_start | subagent_end | full_text | done`。
 *
 * - `token.content` 是增量正文，前端直接 append 就能实现打字机效果
 * - `full_text.text` 是后端**裁决后的完整答案**（分段取最长那段），
 *   收到后应以它为准覆盖累积文本，避免“多个工具调用拼在一起”
 * - `done` 里带 `engine / elapsed_ms / tool_calls / subagent_outputs`
 */
export const askQuestionStream = (payload, opts) =>
  httpStream('/api/v1/qa/stream', payload, { timeout: LONG_TIMEOUT, ...(opts || {}) });
export const getQaSuggests = (params) => httpGet('/api/v1/qa/suggestions', params);
export const getQaHealth = () => httpGet('/api/v1/qa/health');

/* ---------------- 问答附件（图片走多模态 / 文档走解析器） ----------------
 * 上传是**部分成功**语义：HTTP 永远 200，`data.rejected[]` 里放被拒的文件
 * （类型不支持 / 超限 / magic 不符），前端逐个提示即可，不必整批重传。
 */
/**
 * @param {FormData} formData 含 `files`（可多个）+ `thread_id`
 * @param {{onProgress?: (ratio:number)=>void, timeout?:number}} [opts]
 * @returns {Promise<{items:object[], rejected:{name:string,reason:string}[],
 *   threadId:string, accepted:number, failed:number, limits:object}>}
 */
export const uploadAttachments = (formData, opts) =>
  httpUpload('/api/v1/attachments', formData, { timeout: 180000, ...(opts || {}) });
/** 某会话已上传的附件（重开会话时恢复右栏/消息气泡里的附件卡片） */
export const getAttachments = (threadId, params) =>
  httpGet('/api/v1/attachments', { thread_id: threadId, ...(params || {}) });
export const getAttachment = (id) =>
  httpGet('/api/v1/attachments/' + encodeURIComponent(id));
export const deleteAttachment = (id) =>
  httpDelete('/api/v1/attachments/' + encodeURIComponent(id));
/**
 * 附件原文件的**可访问地址**（`<img src>` / 预览链接直接用）。
 * 后端给的 `previewUrl` 已是同源 `/api/v1/...`，跨域部署时补上 `VITE_API_BASE`。
 */
export const attachmentUrl = (dto) => {
  const raw = (dto && (dto.previewUrl || dto.url)) || '';
  if (!raw) return '';
  if (/^https?:\/\//i.test(raw) || !/^\//.test(raw)) return raw;
  return (import.meta.env.VITE_API_BASE || '').replace(/\/$/, '') + raw;
};

/* ---------------- 会话历史（AI智能问答左栏） ----------------
 * 后端 routes/api_v1/conversation_routes.py，数据落 jac_agent.jac_conversation
 * / jac_message（由 /qa/ask、/qa/stream 写入，归档失败不影响问答本身）。
 */
/** 会话列表：{items:[{threadId,title,messageCount,turnCount,lastStatus,createdAt,updatedAt}], total} */
export const getConversations = (params) =>
  httpGet('/api/v1/conversations', clampPage({ page_size: 50, ...(params || {}) }));
/** 会话详情：{conversation, messages:[{id,role,content,toolCalls,subagents,createdAt}]} */
export const getConversation = (threadId, params) =>
  httpGet('/api/v1/conversations/' + encodeURIComponent(threadId), params);
export const renameConversation = (threadId, title) =>
  httpPatch('/api/v1/conversations/' + encodeURIComponent(threadId), { title });
export const deleteConversation = (threadId, params) =>
  httpDelete('/api/v1/conversations/' + encodeURIComponent(threadId), params);
export const batchDeleteConversations = (threadIds, extra) =>
  httpPost(
    '/api/v1/conversations/batch-delete',
    { thread_ids: threadIds, hard: 1, ...(extra || {}) },
    { timeout: LONG_TIMEOUT },
  );
/**
 * 导出会话并触发浏览器下载（md / json）。
 * 文件名由后端 `Content-Disposition` 的 `filename*` 给出（中文完整），
 * 跨域需要服务端 `expose_headers`，已在 server.py 配好。
 */
export const downloadConversation = (threadId, fmt = 'md', fallbackName) =>
  httpDownload(
    '/api/v1/conversations/' + encodeURIComponent(threadId) + '/export',
    { fmt, download: 1 },
    { fallbackName: fallbackName || `conversation.${fmt === 'json' ? 'json' : 'md'}` },
  );

/* ---------------- 例行化巡检中心（三层：计划 / 批次 / 告警实例） ----------------
 * 后端契约见 routes/api_v1/inspect_routes.py：
 *   写接口一律 POST/PATCH + Query 参数（不放在 body 里），
 *   参数错误回 400 + error.detail，前端直接把 error.message 弹给用户。
 */
const INSPECT = '/api/v1/inspect';
const ipath = (p) => INSPECT + p;
/** 告警实例 id 形如 ALM-SPC-1a2b3c4d5e，路径里要转义 */
const aid = (id) => encodeURIComponent(String(id));

/** 首页卡片：{taskTotal, taskEnabled, lastRun, nextRun, runs24h, failed24h, hits24h, pending} */
export const getInspectOverview = () => httpGet(ipath('/overview'));
/** 告警实例计数：{total, byStatus, byLevel, byKind, pending, latestSeen} */
export const getInspectStats = () => httpGet(ipath('/stats'));
/** 调度器状态：{enabled, running, timezone, jobs:[{taskId, nextRunAt}]} */
export const getInspectScheduler = () => httpGet(ipath('/scheduler'));

/** 计划列表：enabled_only=1 只看启用中 */
export const getInspectPlans = (params) => httpGet(ipath('/plans'), params);
/** 改 cron / 启停 / 阈值（params 为对象，这里序列化成 JSON 字符串） */
export const updateInspectPlan = (taskId, { cron, enabled, params } = {}) =>
  httpPatch(ipath('/plans/' + encodeURIComponent(taskId)), null, {
    params: {
      cron,
      enabled: enabled == null ? null : enabled ? 1 : 0,
      params: params ? JSON.stringify(params) : null,
    },
  });
/** 立即执行一次（不等 cron）；扫描量可能较大，单独放宽超时 */
export const runInspectPlan = (taskId) =>
  httpPost(ipath('/plans/' + encodeURIComponent(taskId) + '/run'), null, { timeout: LONG_TIMEOUT });
/** 一键全跑（演示 / 补数） */
export const runAllInspections = () =>
  httpPost(ipath('/run-all'), null, { timeout: LONG_TIMEOUT });

/** 执行台账（分页） */
export const getInspectRuns = (params) => httpGet(ipath('/runs'), clampPage({ page_size: 20, ...(params || {}) }));
/** 每个计划最近一次批次 {taskId: run|null} */
export const getLatestInspectRuns = () => httpGet(ipath('/runs/latest'));

/** 告警实例（分页，可按 kind/level/status/keyword 过滤） */
export const getInspectAlarms = (params) =>
  httpGet(ipath('/alarms'), clampPage({ page_size: 20, ...(params || {}) }));
export const getInspectAlarm = (id) => httpGet(ipath('/alarms/' + aid(id)));
export const ackInspectAlarm = (id, params) =>
  httpPost(ipath('/alarms/' + aid(id) + '/ack'), null, { params });
export const muteInspectAlarm = (id, params) =>
  httpPost(ipath('/alarms/' + aid(id) + '/mute'), null, { params });
export const closeInspectAlarm = (id, params) =>
  httpPost(ipath('/alarms/' + aid(id) + '/close'), null, { params });
export const dispatchInspectAlarm = (id, params) =>
  httpPost(ipath('/alarms/' + aid(id) + '/dispatch'), null, { params });
