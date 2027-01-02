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
import { httpDelete, httpDownload, httpGet, httpGetBlob, httpPatch, httpPost, httpPut, httpStream, httpUpload } from './http';

export { ApiError, pageMeta } from './http';

/* ---------------- 账号认证 ---------------- */
export const getCaptcha = () => httpGet('/api/v1/auth/captcha');
export const registerAccountRequest = (payload) => httpPost('/api/v1/auth/register/request', payload);
export const registerAccountVerify = (payload) => httpPost('/api/v1/auth/register/verify', payload);
export const loginAccount = (payload) => httpPost('/api/v1/auth/login', payload);
export const logoutAccount = (opts) => httpPost('/api/v1/auth/logout', undefined, opts);
export const activateDevice = () => httpPost('/api/v1/auth/device/activate');
export const autoLogin = () => httpPost('/api/v1/auth/auto-login');
export const getCurrentUser = (opts) => httpGet('/api/v1/auth/me', undefined, opts);
export const changePassword = (payload) => httpPost('/api/v1/auth/password/change', payload);
export const forgotPassword = (username) => httpPost('/api/v1/auth/password/forgot', { username });
export const verifyResetCode = (otpId, code) => httpPost('/api/v1/auth/password/verify', { otpId, code });
export const resetPassword = (payload) => httpPost('/api/v1/auth/password/reset', payload);

/* ---------------- 系统管理员 · 账号管理 ---------------- */
export const listAdminUsers = (params) => httpGet('/api/v1/admin/users', params);
export const createAdminUser = (payload) => httpPost('/api/v1/admin/users', payload);
export const updateAdminUser = (uid, payload) => httpPatch('/api/v1/admin/users/' + encodeURIComponent(uid), payload);
export const approveAdminUser = (uid, payload) => httpPost('/api/v1/admin/users/' + encodeURIComponent(uid) + '/approve', payload);
export const unlockAdminUser = (uid) => httpPost('/api/v1/admin/users/' + encodeURIComponent(uid) + '/unlock');
export const resetAdminUserPassword = (uid, payload) => httpPost('/api/v1/admin/users/' + encodeURIComponent(uid) + '/reset-password', payload);
export const setAdminUserPassword = (uid, payload) => httpPost('/api/v1/admin/users/' + encodeURIComponent(uid) + '/set-password', payload);
export const deleteAdminUser = (uid, payload) => httpDelete('/api/v1/admin/users/' + encodeURIComponent(uid), undefined, { body: payload });
export const testAdminUserNotify = (uid) => httpPost('/api/v1/admin/users/' + encodeURIComponent(uid) + '/notify-test');
export const listResourceQuotas = (params) => httpGet('/api/v1/admin/resource-quotas', params);
export const updateResourceQuota = (uid, payload) => httpPut('/api/v1/admin/resource-quotas/' + encodeURIComponent(uid), payload);
export const getResourceStatus = () => httpGet('/api/v1/admin/resource-status');
export const queryAuditLogs = (params) => httpGet('/api/v1/audit/logs', params);
export const verifyAuditLogs = (params) => httpGet('/api/v1/audit/verify', params);

/** Agent 链路可能跑 10–30s，问答接口单独放宽超时 */
const LONG_TIMEOUT = 90000;
/**
 * 流式问答专用超时（毫秒）。多轮工具调用可能跑几分钟，不能沿用普通接口的 90s：
 *   - VITE_CHAT_STREAM_TIMEOUT_MS       总时长上限，默认 5 分钟；
 *   - VITE_CHAT_STREAM_IDLE_TIMEOUT_MS  两条 SSE 帧之间的最长空闲，默认 2 分钟。
 */
const CHAT_STREAM_TIMEOUT_MS =
  Number(import.meta.env.VITE_CHAT_STREAM_TIMEOUT_MS) || 300000;
const CHAT_STREAM_IDLE_TIMEOUT_MS =
  Number(import.meta.env.VITE_CHAT_STREAM_IDLE_TIMEOUT_MS) || 120000;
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

/* 全量供应商五维画像（upstream_etl 预计算落库：来料/过程/交付/整改/变更与索赔） */
export const getFullSupplierProfiles = (params) =>
  httpGet('/api/v1/supplier/full/profiles', clampPage({ page_size: 20, ...(params || {}) }));
export const getFullSupplierProfile = (code, params) =>
  httpGet('/api/v1/supplier/full/profiles/' + encodeURIComponent(code), params);

/* 画像实时钻取（只读 ODS 原始明细；口径与 upstream_etl 一致，统计窗口可覆盖） */
export const getFullSupplierProfileDrilldownSummary = (code, params) =>
  httpGet(
    '/api/v1/supplier/full/profiles/' + encodeURIComponent(code) + '/drilldown/summary',
    params,
    { timeout: LONG_TIMEOUT },
  );
export const getFullSupplierProfileDrilldownRecords = (code, params) =>
  httpGet(
    '/api/v1/supplier/full/profiles/' + encodeURIComponent(code) + '/drilldown/records',
    clampPage({ page_size: 50, ...(params || {}) }),
    { timeout: LONG_TIMEOUT },
  );
export const downloadFullSupplierProfileDrilldown = (code, params, opts = {}) =>
  httpDownload(
    '/api/v1/supplier/full/profiles/' + encodeURIComponent(code) + '/drilldown/export',
    params,
    {
      fallbackName: `supplier_${String(code || 'drilldown').replace(/[^A-Za-z0-9._-]+/g, '_')}_drilldown.csv`,
      timeout: LONG_TIMEOUT,
      ...(opts || {}),
    },
  );

/* ---------------- 涂装工艺设备预测性维护（PdM） ---------------- */
export const getEquipment = (params) => httpGet('/api/v1/equipment/health', params);
/** 车间健康总览：KPI + 区域矩阵 + TopN 风险 + 告警/工单/提前量 */
export const getPdmOverview = (params) => httpGet('/api/v1/equipment/pdm/overview', params);
/** 近 N 小时测点越限/异常汇总（默认 24h，锚定 TDengine 数据末端，独立缓存） */
export const getPdmTsSummary = (params, opts) =>
  httpGet('/api/v1/equipment/pdm/ts-summary', params, opts);
/** PF-01 非生产候选窗口（影子模式；确认前不影响评分/告警） */
export const getNonprodCandidates = (params) =>
  httpGet('/api/v1/equipment/nonprod/candidates', params);
export const confirmNonprodCandidate = (id, payload) =>
  httpPost('/api/v1/equipment/nonprod/candidates/' + encodeURIComponent(id) + '/confirm', payload || {});
export const rejectNonprodCandidate = (id, payload) =>
  httpPost('/api/v1/equipment/nonprod/candidates/' + encodeURIComponent(id) + '/reject', payload || {});
/** 生产日历手动覆盖（全厂/产线/区域/设备） */
export const getProductionCalendarOptions = () =>
  httpGet('/api/v1/equipment/production-calendar/options');
export const getProductionCalendarOverrides = (params) =>
  httpGet('/api/v1/equipment/production-calendar/overrides', params);
export const previewProductionCalendarOverride = (payload) =>
  httpPost('/api/v1/equipment/production-calendar/overrides/preview', payload || {});
export const saveProductionCalendarOverride = (payload) =>
  httpPost('/api/v1/equipment/production-calendar/overrides', payload || {});
export const revokeProductionCalendarOverride = (id, payload) =>
  httpPost('/api/v1/equipment/production-calendar/overrides/' + encodeURIComponent(id) + '/revoke', payload || {});
export const recalculateHealthDay = (payload) =>
  httpPost('/api/v1/equipment/production-calendar/recalculate', payload || {});

/* ---------------- 知识库 / 图谱 ---------------- */
export const getKnowledge = (params) => httpGet('/api/v1/knowledge/package', params);
export const getFmeaList = (params) => httpGet('/api/v1/fmea/list', params);

// ── PFMEA 工作台（CRUD / 审计 / 图同步）──────────────────────
export const getFmeaMeta = () => httpGet('/api/v1/fmea/meta');
export const getFmeaStats = () => httpGet('/api/v1/fmea/stats');
export const getFmeaDetail = (fmId, params) =>
  httpGet('/api/v1/fmea/' + encodeURIComponent(fmId), params);
export const createFmea = (payload) => httpPost('/api/v1/fmea', payload);
export const updateFmea = (fmId, payload) =>
  httpPatch('/api/v1/fmea/' + encodeURIComponent(fmId), payload);
export const deleteFmea = (fmId) =>
  httpDelete('/api/v1/fmea/' + encodeURIComponent(fmId));
export const restoreFmea = (fmId) =>
  httpPost('/api/v1/fmea/' + encodeURIComponent(fmId) + '/restore');
export const getFmeaHistory = (fmId, params) =>
  httpGet('/api/v1/fmea/' + encodeURIComponent(fmId) + '/history', params);
export const syncFmeaGraph = (fmId) =>
  httpPost('/api/v1/fmea/' + encodeURIComponent(fmId) + '/graph-sync');
export const getFmeaGraphSyncStatus = () => httpGet('/api/v1/fmea/graph-sync/status');
export const runFmeaGraphSync = (params) =>
  httpPost('/api/v1/fmea/graph-sync/run', null, { params });

// ── 知识库文档（上传 / 解析 / 分片 / 预览 / 检索）─────────────
export const getKbDocuments = (params) =>
  httpGet('/api/v1/kb/documents', clampPage({ page_size: 20, ...(params || {}) }));
export const getKbDocument = (docId) =>
  httpGet('/api/v1/kb/documents/' + encodeURIComponent(docId));
export const uploadKbDocument = (formData, opts) =>
  httpUpload('/api/v1/kb/upload', formData, { timeout: 180000, ...(opts || {}) });
export const parseKbDocument = (docId, params) =>
  httpPost('/api/v1/kb/documents/' + encodeURIComponent(docId) + '/parse', null, { params });
export const chunkKbDocument = (docId, params) =>
  httpPost('/api/v1/kb/documents/' + encodeURIComponent(docId) + '/chunk', null, { params });
export const getKbChunks = (docId) =>
  httpGet('/api/v1/kb/documents/' + encodeURIComponent(docId) + '/chunks');
export const previewKbDocument = (docId, params) =>
  httpGet('/api/v1/kb/documents/' + encodeURIComponent(docId) + '/preview', params);
export const deleteKbDocument = (docId) =>
  httpDelete('/api/v1/kb/documents/' + encodeURIComponent(docId));
export const kbDownloadUrl = (docId, inline = 0) =>
  '/api/v1/kb/documents/' + encodeURIComponent(docId) + '/download?inline=' + (inline ? 1 : 0);
export const downloadKbDocument = (docId, inline = 0) =>
  httpDownload(
    '/api/v1/kb/documents/' + encodeURIComponent(docId) + '/download',
    { inline: inline ? 1 : 0 },
    { fallbackName: `${docId}.bin` },
  );
export const fetchKbDocumentBlob = (docId, inline = 0) =>
  httpGetBlob(
    '/api/v1/kb/documents/' + encodeURIComponent(docId) + '/download',
    { inline: inline ? 1 : 0 },
  );

// ── PFMEA 文档抽取与候选审核 ────────────────────────────────
export const createFmeaExtractJob = (payload) =>
  httpPost('/api/v1/fmea/extract/jobs', payload);
export const getFmeaExtractJobs = (params) =>
  httpGet('/api/v1/fmea/extract/jobs', clampPage({ page_size: 20, ...(params || {}) }));
export const getFmeaExtractJob = (jobId) =>
  httpGet('/api/v1/fmea/extract/jobs/' + encodeURIComponent(jobId));
export const cancelFmeaExtractJob = (jobId) =>
  httpPost('/api/v1/fmea/extract/jobs/' + encodeURIComponent(jobId) + '/cancel');
export const getFmeaCandidates = (params) =>
  httpGet('/api/v1/fmea/extract/candidates', clampPage({ page_size: 50, ...(params || {}) }));
export const getFmeaCandidate = (candidateId) =>
  httpGet('/api/v1/fmea/extract/candidates/' + encodeURIComponent(candidateId));
export const updateFmeaCandidate = (candidateId, payload) =>
  httpPatch('/api/v1/fmea/extract/candidates/' + encodeURIComponent(candidateId), payload);
export const approveFmeaCandidate = (candidateId, payload) =>
  httpPost('/api/v1/fmea/extract/candidates/' + encodeURIComponent(candidateId) + '/approve', payload || {});
export const rejectFmeaCandidate = (candidateId, payload) =>
  httpPost('/api/v1/fmea/extract/candidates/' + encodeURIComponent(candidateId) + '/reject', payload || {});
export const batchReviewFmeaCandidates = (payload) =>
  httpPost('/api/v1/fmea/extract/candidates/batch-review', payload);

/* ---------------- 整改工单 ---------------- */
export const getRectify = (params) =>
  httpGet('/api/v1/rectify/list', clampPage({ page_size: 20, ...(params || {}) }));
export const getRectifyStats = (params) => httpGet('/api/v1/rectify/stats', params);
export const getRectifyDetail = (rwNo) =>
  httpGet('/api/v1/rectify/' + encodeURIComponent(rwNo));
export const createRectify = (payload) => httpPost('/api/v1/rectify', payload);
export const updateRectify = (rwNo, payload) =>
  httpPatch('/api/v1/rectify/' + encodeURIComponent(rwNo), payload);
export const feedbackRectify = (rwNo, payload) =>
  httpPost('/api/v1/rectify/' + encodeURIComponent(rwNo) + '/feedback', payload);
export const verifyRectify = (rwNo, payload) =>
  httpPost('/api/v1/rectify/' + encodeURIComponent(rwNo) + '/verify', payload);
export const closeRectify = (rwNo, payload) =>
  httpPost('/api/v1/rectify/' + encodeURIComponent(rwNo) + '/close', payload);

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
/** 数据源（TDengine 超级表）的系列数、读数、时间跨度；时序库连不上时仍 200 且 available=false */
export const getTsSources = (params) => httpGet('/api/v1/ts/sources', params);
/** 点位网格：source=equip（默认且唯一），可选 group / keyword / live=0（跳过现查统计） */
export const getTsPoints = (params) => httpGet('/api/v1/ts/points', params);
/**
 * 单条曲线的读数 + 窗口统计。
 * @param {object} params source / entity / param / start / end / days /
 *   profile(raw|decimated) / max_points / with_status
 */
export const getTsSamples = (params, opts) =>
  httpGet('/api/v1/ts/samples', params, opts);
/**
 * 单系列任意区间异常检测（越限/抖动/异常抖动/野值/漂移/卡滞）。
 * @param {object} params source / entity / param / start / end / days /
 *   run_state / methods / baseline_days / include_samples
 */
export const getTsAnomalies = (params, opts) =>
  httpGet('/api/v1/ts/anomalies', params, opts);
/** AI 问答图表数据（有界曲线 + 异常点/段，只读） */
export const getTsChart = (params, opts) =>
  httpGet('/api/v1/ts/chart', params, opts);
/**
 * 全厂实时扫描快照（60 分钟窗，2s 轮询）。
 * @param {object} params cursor / window_minutes / baseline_hours / metrics /
 *   entities / methods / max_series / max_findings / anchor / include_series / refresh
 */
export const getTsLiveScan = (params, opts) =>
  httpGet('/api/v1/ts/live/scan', params, opts);
/** 单设备多测点异常检测（不传 param 时检测全部可用六测点） */
/** 时序异常规则字典（规则码/算法/各测点生效阈值），供“规则详情”弹窗使用 */
export const getTsAnomalyRules = (params) =>
  httpGet('/api/v1/ts/anomaly-rules', params);
export const getEquipmentTsAnomaly = (code, params) =>
  httpGet('/api/v1/equipment/' + encodeURIComponent(code) + '/ts-anomaly', params);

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
  httpStream('/api/v1/qa/stream', payload, {
    timeout: CHAT_STREAM_TIMEOUT_MS,
    idleTimeout: CHAT_STREAM_IDLE_TIMEOUT_MS,
    ...(opts || {}),
  });
export const getQaSuggests = (params) => httpGet('/api/v1/qa/suggestions', params);
export const getQaHealth = () => httpGet('/api/v1/qa/health');
/**
 * 服务元信息（裸接口 ``GET /meta``，无包络）。
 *
 * 欢迎区用它显示「{n} 张真实表 / {n} 个工艺参数点 / {n} 个技能」这类容量标签，
 * 用户一眼能看出这个 Agent 到底连了什么，而不是对着一个空输入框发呆。
 */
export const getMeta = () => httpGet('/meta');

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
export const fetchAttachmentBlob = (id, download = 0) =>
  httpGetBlob(
    '/api/v1/attachments/' + encodeURIComponent(id) + '/content',
    { download: download ? 1 : 0 },
    { timeout: 120000 },
  );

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
/**
 * 会话「执行过程」回放：`{threadId, title, turns:[{messageId, elapsedMs,
 * usage, createdAt, steps:[{step_id,kind,label,name,state,start_ms,
 * duration_ms,args,preview,ok}]}]}`。
 *
 * 打开历史会话时要一次性把每轮的步骤补回来——只拉详情的话时间线是空的。
 */
export const getConversationTrace = (threadId, params) =>
  httpGet('/api/v1/conversations/' + encodeURIComponent(threadId) + '/trace', params);
/** 会话用量摘要：`{turnCount, toolCalls, subagentCount, tokens, elapsedMs, chars}` */
export const getConversationStats = (threadId) =>
  httpGet('/api/v1/conversations/' + encodeURIComponent(threadId) + '/stats');
/** 答复质量反馈（落 jac_message.feedback / feedback_note；失败只记日志） */
export const sendQaFeedback = (payload) => httpPost('/api/v1/qa/feedback', payload);

/* ---------------- 分析报告（finalize_report 产出物） ----------------
 * 列表以 `jac_report` 表为入口、正文从数据库文件表读取，文件不存在时
 * `hasMarkdown=false`，前端如实标「文件已清理」，不伪造内容。
 */
/** 报告列表：{items:[{id,threadId,title,kind,format,size,fileId,hasMarkdown,hasHtml,createdAt}], total} */
export const listReports = (params) =>
  httpGet('/api/v1/reports', clampPage({ page_size: 20, ...(params || {}) }));
/** 报告详情：元信息 + `markdown` / `html` 正文 */
export const getReport = (reportId, params) =>
  httpGet('/api/v1/reports/' + encodeURIComponent(reportId), params);
/** 下载报告（fmt='md' 取原始 Markdown，'html' 取后端渲染好的单页 HTML） */
export const downloadReport = (reportId, fmt = 'md', opts = {}) =>
  httpDownload(
    '/api/v1/reports/' + encodeURIComponent(reportId) + '/download',
    { fmt, inline: opts.inline ? 1 : 0 },
    { fallbackName: opts.fallbackName || `report.${fmt === 'html' ? 'html' : 'md'}` },
  );
/** 下载服务端登记文件（只接受 fileId，不接受路径）。 */
export const downloadFile = (fileId, fallbackName) =>
  httpDownload(
    '/api/v1/files/' + encodeURIComponent(fileId),
    null,
    { fallbackName: fallbackName || 'file.md' },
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

/* ---------------- 预警工单闭环（PF-03～PF-10） ----------------
 * 写接口用 JSON body：{requestId, version, ...}，requestId 由页面每次弹窗动作
 * 生成一次并在重试时复用；version 用于乐观锁，冲突时刷新工单再操作。
 */
const WPATH = '/api/v1/warning';
const wpath = (p) => WPATH + p;
const wq = (domain, params) => {
  const out = { ...(params || {}) };
  if (domain) out.domain = domain;
  return out;
};
const wopts = (domain) => (domain ? { params: { domain } } : undefined);
export const getWarningMeta = (domain = 'paint') => httpGet(wpath('/meta'), wq(domain));
export const getWarningStats = (domain = 'paint') => httpGet(wpath('/stats'), wq(domain));
export const getWarningAssignees = (domain = 'paint') => httpGet(wpath('/assignees'), wq(domain));
export const getWarningTickets = (params, domain = 'paint') =>
  httpGet(wpath('/tickets'), clampPage({ page_size: 20, ...wq(domain, params) }));
export const getWarningTicket = (no, domain = 'paint') =>
  httpGet(wpath('/tickets/' + aid(no)), wq(domain));
export const getWarningDispositions = (params, domain = 'paint') =>
  httpGet(wpath('/dispositions'), wq(domain, params));
export const confirmWarningTicket = (no, payload, domain = 'paint') =>
  httpPost(wpath('/tickets/' + aid(no) + '/confirm'), payload, wopts(domain));
export const dispatchWarningTicket = (no, payload, domain = 'paint') =>
  httpPost(wpath('/tickets/' + aid(no) + '/dispatch'), payload, wopts(domain));
export const closeWarningTicket = (no, payload, domain = 'paint') =>
  httpPost(wpath('/tickets/' + aid(no) + '/close'), payload, wopts(domain));
export const reopenWarningTicket = (no, payload, domain = 'paint') =>
  httpPost(wpath('/tickets/' + aid(no) + '/reopen'), payload, wopts(domain));
export const reassignWarningTicket = (no, payload, domain = 'paint') =>
  httpPost(wpath('/tickets/' + aid(no) + '/reassign'), payload, wopts(domain));
export const batchConfirmWarning = (payload, domain = 'paint') =>
  httpPost(wpath('/tickets/batch-confirm'), payload, wopts(domain));
export const batchCloseWarning = (payload, domain = 'paint') =>
  httpPost(wpath('/tickets/batch-close'), payload, wopts(domain));
export const getWarningOwnerCandidates = (no, domain = 'paint') =>
  httpGet(wpath('/tickets/' + aid(no) + '/owner-candidates'), wq(domain));
export const getWarningNotificationPreview = (no, params, domain = 'paint') =>
  httpGet(wpath('/tickets/' + aid(no) + '/notification-preview'), wq(domain, params));
export const getWarningNotifications = (no, params, domain = 'paint') =>
  httpGet(wpath('/tickets/' + aid(no) + '/notifications'), wq(domain, params));
export const notifyWarningTicket = (no, payload, domain = 'paint') =>
  httpPost(wpath('/tickets/' + aid(no) + '/notify'), payload, wopts(domain));
export const retryWarningNotification = (id, domain = 'paint') =>
  httpPost(wpath('/notifications/' + aid(id) + '/retry'), null, wopts(domain));
export const getWarningOwnerRules = (params, domain = 'paint') =>
  httpGet(wpath('/admin/owner-rules'), wq(domain, params));
export const createWarningOwnerRule = (payload, domain = 'paint') =>
  httpPost(wpath('/admin/owner-rules'), payload, wopts(domain));
export const updateWarningOwnerRule = (id, payload, domain = 'paint') =>
  httpPatch(wpath('/admin/owner-rules/' + aid(id)), payload, wopts(domain));
export const getWarningNotifyHealth = (domain = 'paint') =>
  httpGet(wpath('/admin/notify-health'), wq(domain));
export const getWarningAreas = (domain = 'paint') => httpGet(wpath('/areas'), wq(domain));
export const previewWarningSilence = (area, params, domain = 'paint') =>
  httpGet(wpath('/areas/' + aid(area) + '/silence-preview'), wq(domain, params));
export const createWarningSilence = (area, payload, domain = 'paint') =>
  httpPost(wpath('/areas/' + aid(area) + '/silences'), payload, wopts(domain));
export const revokeWarningSilence = (id, payload, domain = 'paint') =>
  httpPost(wpath('/silences/' + aid(id) + '/revoke'), payload, wopts(domain));
export const sweepWarningTickets = (domain = 'paint') =>
  httpPost(wpath('/admin/sweep'), null, wopts(domain));

/* ---------------- 拧紧质量分析（ToolsNet / SQL Server 只读通道） ----------------
 * 契约见 routes/api_v1/tightening_routes.py。要点：
 *   1. `serial` 是 ACDC.Tool.SerialNumber（枪），不是设备编号；
 *   2. 不传 start/end 时后端按 `hours` 从 **数据的 MAX(ResultDateTime)** 往前推，
 *      不是从"现在"往前推 —— 本库最新数据停在 2026-12-10；
 *   3. `status` 默认 all。本库状态是随机分配的，按 ok 过滤会丢掉 ~82% 样本。
 */
const TIGHT = '/api/v1/tightening';
const tpath = (p) => TIGHT + p;
/** 空字符串/undefined 一律不发，避免后端把 "" 当成合法 serial */
const tightParams = (params) => {
  const out = {};
  Object.entries(params || {}).forEach(([k, v]) => {
    if (v !== '' && v != null) out[k] = v;
  });
  return out;
};

/** 筛选项：枪清单 / 指标元数据 / 粒度 / 数据时间锚点（默认窗口的 end） */
export const getTighteningFilters = (params) =>
  httpGet(tpath('/filters'), tightParams(params));
/** 实时曲线：metric=all 时一次请求带回扭矩/角度/旋入角三组数据 */
export const getTighteningSeries = (params) =>
  httpGet(tpath('/series'), tightParams(params));
/** 过程能力：Cp/Cpk/Pp/Ppk + 等级 + 规格限来源 */
export const getTighteningCpk = (params) =>
  httpGet(tpath('/cpk'), tightParams(params));
/** I-MR 控制图 + Nelson 判异 */
export const getTighteningSpc = (params) =>
  httpGet(tpath('/spc'), tightParams(params));
/** 按枪汇总（横向比较，规格限统一取配置基准） */
export const getTighteningStats = (params) =>
  httpGet(tpath('/stats'), tightParams(params));
/** 原始结果分页明细；分页信息在 meta 里 */
export const getTighteningDetail = (params) =>
  httpGet(tpath('/detail'), tightParams(clampPage({ page_size: 20, ...(params || {}) })));
/** 根因分析（供应商穿透）：后端 Phase D 交付前固定 501 */
export const getTighteningRootCause = (params) =>
  httpGet(tpath('/rootcause'), tightParams(params));
/** 读取/入队单条拧紧判异的根因分析（快速返回，LLM 由后台线程生成） */
export const analyzeTighteningRootCause = (payload, opts) =>
  httpPost(tpath('/rootcause/analyze'), payload, { timeout: 30000, ...(opts || {}) });
/** 读取根因分析缓存结果/后台生成状态（弹窗轮询） */
export const getTighteningRootCauseAnalysis = (anomalyId, opts) =>
  httpGet(tpath('/rootcause/analysis'), { anomalyId }, opts);

/* ---------------- 拧紧异常 / 根因关联 / 快照（TS-03/04/05） ---------------- */
export const getTighteningAlerts = (params) =>
  httpGet(tpath('/alerts'), tightParams(params));
export const getTighteningAlert = (id) =>
  httpGet(tpath('/alerts/' + encodeURIComponent(id)));
export const getTighteningAlertSummary = () => httpGet(tpath('/alerts/summary'));
export const scanTighteningAlerts = (payload = {}) =>
  httpPost(tpath('/alerts/scan'), payload, { timeout: LONG_TIMEOUT });
export const getTighteningRootCauseCases = () => httpGet(tpath('/rootcause/cases'));
export const getTighteningRootCauseCase = (caseId) =>
  httpGet(tpath('/rootcause/cases/' + encodeURIComponent(caseId)));
export const setTighteningCorrelation = (payload) => httpPost(tpath('/correlations'), payload);
export const updateTighteningCorrelation = (corrId, payload) =>
  httpPatch(tpath('/correlations/' + encodeURIComponent(corrId)), payload);
export const getTighteningSyncStatus = () => httpGet(tpath('/sync/status'));
export const runTighteningSync = (payload = {}) =>
  httpPost(tpath('/sync/run'), payload, { timeout: LONG_TIMEOUT });
export const getTighteningAudit = (params) => httpGet(tpath('/audit'), params);
export const getFeishuHealth = () => httpGet(tpath('/feishu/health'));
export const sendFeishuTest = (payload) => httpPost(tpath('/notify/test'), payload);


/* ---------------- 区块链存证（横向能力） ---------------- */
const EVIDENCE = '/api/v1/evidence';

/** 存证类型清单：`[{value, label, desc, needPayload}]` */
export const getEvidenceTypes = () => httpGet(EVIDENCE + '/types');
/** 台账分页：筛选 kind/status/keyword/start/end；**不返回 payload 全文** */
export const getEvidenceList = (params) =>
  httpGet(EVIDENCE + '/list', clampPage({ page: 1, page_size: 20, ...(params || {}) }));
/** 单条详情（含 payload 与复算哈希，用于人工比对） */
export const getEvidenceDetail = (kind, refId) =>
  httpGet(EVIDENCE + '/detail', { kind, ref_id: refId });
/** 看板：状态/类型分布 + 按日趋势 + 成功率 + 链配置摘要 */
export const getEvidenceStats = (params) => httpGet(EVIDENCE + '/stats', params);
/** 网关连通性与脱敏配置 */
export const getChainInfo = () => httpGet(EVIDENCE + '/chain-info');

/**
 * 登记并存证。`params` 走 querystring（kind/ref_id/ref_ids/summary/chain），
 * `payload` 走 body（trace / rca 这类无统一来源的类型必须显式给内容）。
 * 上链失败**不抛**：返回 `{ok:false, item.status:'failed', item.lastError}`。
 */
export const submitEvidence = (params, payload) =>
  httpPost(EVIDENCE + '/submit', payload == null ? null : payload, { params });
/** 回链校验（重算 dataDetails 哈希并比对） */
export const verifyEvidence = (params) => httpPost(EVIDENCE + '/verify', null, { params });
/** 补链：对 failed / local_hash 的记录重新上链 */
export const retryEvidence = (params) => httpPost(EVIDENCE + '/retry', null, { params });

/* ---------------- 视觉检测（批量检测任务 + 训练样本维护） ----------------
 * 后端契约见 routes/api_v1/vision_routes.py 与 services/vision.py：
 *   批量检测：multipart `files`（可多张）+ 可选 `threshold` → 后台任务 → 轮询详情；
 *   结果与标注图地址由 DTO 给出相对路径，跨域部署时用 visionUrl 补 VITE_API_BASE。
 *   样本维护：multipart `images` + `sample_type`(normal/abnormal) + 可选 `annotations`
 *   （VOC XML / JSON，按文件名 stem 配对）；写操作走 X-Role / X-Operator。
 */
const VISION = '/api/v1/vision';
const vpath = (p) => VISION + p;
const vseg = (s) => encodeURIComponent(String(s));

/** 相对路径补上 VITE_API_BASE（与 attachmentUrl 一致；绝对地址原样返回） */
export const visionUrl = (raw) => {
  if (!raw) return '';
  if (/^https?:\/\//i.test(raw) || !/^\//.test(raw)) return raw;
  return (import.meta.env.VITE_API_BASE || '').replace(/\/$/, '') + raw;
};

/** 元数据：接口配置 / 上传限制 / 样本类型 / 导出格式 */
export const getVisionMeta = () => httpGet(vpath('/meta'));

/** 创建批量检测任务（FormData: files[key]*, threshold?）；后台执行，返回任务 DTO + rejected */
export const createVisionTask = (formData, opts) =>
  httpUpload(vpath('/tasks'), formData, { timeout: 180000, ...(opts || {}) });
export const getVisionTasks = (params) =>
  httpGet(vpath('/tasks'), clampPage({ page: 1, page_size: 20, ...(params || {}) }));
export const getVisionTask = (taskId) => httpGet(vpath('/tasks/' + vseg(taskId)));
export const cancelVisionTask = (taskId) =>
  httpPost(vpath('/tasks/' + vseg(taskId) + '/cancel'));
export const deleteVisionTask = (taskId) =>
  httpDelete(vpath('/tasks/' + vseg(taskId)));
/** 导出检测结果并触发浏览器下载（json/csv/xml_zip/annotated_zip/originals_zip/report_pdf/bundle_zip） */
export const downloadVisionTaskExport = (taskId, format = 'json', opts = {}) =>
  httpDownload(
    vpath('/tasks/' + vseg(taskId) + '/export'),
    { format },
    { timeout: 180000, fallbackName: opts.fallbackName || `${taskId}.${format === 'report_pdf' ? 'pdf' : 'zip'}`, ...(opts || {}) },
  );
const visionImageUrl = (taskId, imageId, kind, opts = {}) => {
  const base = visionUrl(vpath('/tasks/' + vseg(taskId) + '/images/' + vseg(imageId) + '/' + kind));
  const qs = new URLSearchParams();
  if (opts.download) qs.set('download', '1');
  if (opts.version != null && opts.version !== '') qs.set('v', String(opts.version));
  const query = qs.toString();
  return query ? `${base}${base.includes('?') ? '&' : '?'}${query}` : base;
};
/**
 * 带登录令牌取回视觉检测图片 Blob（图片 <img> 无法自动携带 Authorization，
 * 必须走这里取 Blob 后再生成 objectURL）。
 */
export const fetchVisionTaskImage = (taskId, imageId, kind = 'original', opts = {}) => {
  const safeKind = kind === 'annotated' ? 'annotated' : 'original';
  return httpGetBlob(
    vpath('/tasks/' + vseg(taskId) + '/images/' + vseg(imageId) + '/' + safeKind),
    { download: opts.download ? 1 : null, v: opts.version != null ? String(opts.version) : null },
    { timeout: 120000, ...(opts || {}) },
  );
};
export const fetchVisionSampleImage = (sampleId) =>
  httpGetBlob(vpath('/samples/' + vseg(sampleId) + '/image'), null, { timeout: 120000 });
export const visionTaskOriginalUrl = (taskId, imageId, opts = {}) =>
  visionImageUrl(taskId, imageId, 'original', opts);
export const visionTaskAnnotatedUrl = (taskId, imageId, opts = {}) =>
  visionImageUrl(taskId, imageId, 'annotated', opts);
/** 下载单张原图或标注图（kind: original / annotated） */
export const downloadVisionTaskImage = (taskId, imageId, kind = 'annotated', opts = {}) => {
  const safeKind = kind === 'original' ? 'original' : 'annotated';
  const fallback = opts.fallbackName
    || (safeKind === 'annotated' ? `${String(opts.filename || imageId).replace(/\.[^.]+$/, '')}_annotated.png` : (opts.filename || `${imageId}.png`));
  return httpDownload(
    vpath('/tasks/' + vseg(taskId) + '/images/' + vseg(imageId) + '/' + safeKind),
    { download: 1, v: opts.version != null ? String(opts.version) : null },
    { timeout: 120000, ...(opts || {}), fallbackName: fallback },
  );
};
/** 用已保存的检测框重建单张标注图（不重新调用视觉模型） */
export const rebuildVisionTaskAnnotated = (taskId, imageId) =>
  httpPost(vpath('/tasks/' + vseg(taskId) + '/images/' + vseg(imageId) + '/annotated/rebuild'));

/** 批量上传训练样本（FormData: images*, sample_type, annotations*, label?, remark?, batch_id?） */
export const uploadVisionSamples = (formData, opts) =>
  httpUpload(vpath('/samples/upload'), formData, { timeout: 180000, ...(opts || {}) });
export const getVisionSamples = (params) =>
  httpGet(vpath('/samples'), clampPage({ page: 1, page_size: 20, ...(params || {}) }));
export const getVisionSampleStats = () => httpGet(vpath('/samples/stats'));
export const getVisionSampleFacets = () => httpGet(vpath('/samples/facets'));
export const batchVisionSamples = (payload) => httpPost(vpath('/samples/batch'), payload);
export const getVisionSample = (sampleId) =>
  httpGet(vpath('/samples/' + vseg(sampleId)));
export const updateVisionSample = (sampleId, payload) =>
  httpPatch(vpath('/samples/' + vseg(sampleId)), payload);
export const deleteVisionSample = (sampleId, purge = false) =>
  httpDelete(vpath('/samples/' + vseg(sampleId)), { purge: purge ? 1 : 0 });
export const restoreVisionSample = (sampleId) =>
  httpPost(vpath('/samples/' + vseg(sampleId) + '/restore'));
export const visionSampleImageUrl = (sampleId) =>
  visionUrl(vpath('/samples/' + vseg(sampleId) + '/image'));
export const visionSampleAnnotationUrl = (sampleId) =>
  visionUrl(vpath('/samples/' + vseg(sampleId) + '/annotation'));
export const downloadVisionSampleAnnotation = (sampleId, filename, opts = {}) =>
  httpDownload(
    vpath('/samples/' + vseg(sampleId) + '/annotation'),
    null,
    { fallbackName: filename || `${sampleId}.xml`, ...(opts || {}) },
  );
export const downloadVisionSampleImage = (sampleId, filename, opts = {}) =>
  httpDownload(
    vpath('/samples/' + vseg(sampleId) + '/image'),
    null,
    { timeout: 120000, fallbackName: filename || `${sampleId}.img`, ...(opts || {}) },
  );
